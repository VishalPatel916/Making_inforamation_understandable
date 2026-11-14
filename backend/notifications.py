"""Location-based blood request alerts.

When a request is saved, every registered donor in the same city with the same blood
group gets a notification in their in-app inbox, and the request shows up on the
Blood Warriors dashboard with its status. Donors accept or decline; the NGO tracks
the replies and marks the request fulfilled or closed.

Donors come from two places:
  * the donor registry (data/donors.csv, seeded from donor_side.csv), and
  * donor accounts created through /api/auth/register (Neon), via `account_lookup`,
    which main.py sets to auth.find_donor_accounts. Leaving it None (as in tests that
    do not need it) simply means "registry only".

Everything is stored as CSV in data/ like the rest of the runtime data.
"""

import csv
import logging
import os
import re
import shutil
import threading
import time
import urllib.parse
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable, Optional

try:
    from backend import db
    from backend.blood_service import DATA_DIR, ROOT, csv_safe, normalize_blood_group
except ImportError:
    import db
    from blood_service import DATA_DIR, ROOT, csv_safe, normalize_blood_group

logger = logging.getLogger("uvicorn.error")

SEED_DONORS_CSV = ROOT / "donor_side.csv"
DONORS_CSV = Path(os.getenv("DONORS_CSV", DATA_DIR / "donors.csv"))
NOTIFICATIONS_CSV = Path(os.getenv("DONOR_NOTIFICATIONS_CSV", DATA_DIR / "donor_notifications.csv"))
STATUS_CSV = Path(os.getenv("REQUEST_STATUS_CSV", DATA_DIR / "request_status.csv"))

NOTIFICATION_FIELDS = ["Notification_ID", "Request_ID", "Donor_Key", "Donor_Name", "Phone", "Email",
                       "Blood_Group", "City", "Source", "Eligible_Hint", "Status", "Note",
                       "Created_At", "Responded_At"]
STATUS_FIELDS = ["Request_ID", "Status", "Note", "Updated_By", "Updated_At"]

# Statuses the NGO sets by hand; the rest are worked out from donor replies.
MANUAL_STATUSES = ("Open", "Fulfilled", "Closed")
FINAL_STATUSES = ("Fulfilled", "Closed")

# Set by main.py: blood_group -> list of donor accounts ({id, name, email, phone, blood_group, city}).
account_lookup: Optional[Callable[[str], list[dict]]] = None

_lock = threading.Lock()


class NotFound(Exception):
    pass


class Conflict(Exception):
    pass


def now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def ensure_donors_file() -> None:
    if DONORS_CSV.exists():
        return
    DONORS_CSV.parent.mkdir(parents=True, exist_ok=True)
    if SEED_DONORS_CSV.is_file():
        shutil.copyfile(SEED_DONORS_CSV, DONORS_CSV)
        logger.info("Seeded %s from %s", DONORS_CSV, SEED_DONORS_CSV.name)


ensure_donors_file()

# ---------------------------------------------------------------------------
# Matching donors to a request
# ---------------------------------------------------------------------------

CITY_ALIASES = {
    "bangalore": "bengaluru",
    "bengaluru urban": "bengaluru",
    "bombay": "mumbai",
    "navi mumbai": "mumbai",
    "gurgaon": "gurugram",
    "secunderabad": "hyderabad",
    "calcutta": "kolkata",
    "madras": "chennai",
    "vizag": "visakhapatnam",
    "mysuru": "mysore",
    "hubballi": "hubli",
}


def canonical_city(value) -> str:
    """'South Delhi' -> 'delhi', 'Bangalore' -> 'bengaluru', '  Pune ' -> 'pune'."""
    s = re.sub(r"[^a-z ]+", " ", str(value or "").lower())
    s = re.sub(r"\s+", " ", s).strip()
    s = re.sub(r"\s+(city|district)$", "", s)
    if not s:
        return ""
    if s.endswith("delhi"):          # New / South / North / East Delhi are one city here
        return "delhi"
    return CITY_ALIASES.get(s, s)


def phone10(value) -> str:
    digits = re.sub(r"\D", "", str(value or ""))
    return digits[-10:] if len(digits) >= 10 else digits


def read_registry() -> list[dict]:
    """Donors from the registry who agreed to share their data."""
    if not DONORS_CSV.is_file():
        return []
    donors = []
    with DONORS_CSV.open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            if None in row or not (row.get("Donor_ID") or "").strip():
                continue
            row = {k: (v or "").strip() for k, v in row.items()}
            if row.get("Data_Sharing_Consent", "").lower() != "yes":
                continue
            donors.append(row)
    return donors


def eligible_hint(last_donated: str, gender: str, today: Optional[date] = None) -> Optional[bool]:
    """True when enough time has passed since the last whole-blood donation
    (90 days men, 120 days women, NBTC); None when we do not know."""
    try:
        last = date.fromisoformat(last_donated)
    except (TypeError, ValueError):
        return None
    gap = 90 if (gender or "").lower().startswith("m") else 120
    return (today or date.today()) - last >= timedelta(days=gap)


def match_donors(blood_group: str, city: str) -> list[dict]:
    """Every donor with exactly this blood group in this city, accounts first.
    The same person (same phone or email) is listed once."""
    group = normalize_blood_group(blood_group)
    where = canonical_city(city)
    if not group or not where:
        return []

    matches: list[dict] = []
    seen_phones: set[str] = set()
    seen_emails: set[str] = set()

    def add(donor: dict) -> None:
        p, e = phone10(donor["phone"]), donor["email"].lower()
        if (p and p in seen_phones) or (e and e in seen_emails):
            return
        if p:
            seen_phones.add(p)
        if e:
            seen_emails.add(e)
        matches.append(donor)

    if account_lookup is not None:
        try:
            accounts = account_lookup(group) or []
        except Exception as exc:  # the database being down must never block a request
            logger.warning("Donor account lookup failed, using the registry only: %s", str(exc)[:200])
            accounts = []
        for a in accounts:
            if normalize_blood_group(a.get("blood_group")) != group or canonical_city(a.get("city")) != where:
                continue
            add({"key": f"user:{a['id']}", "name": str(a.get("name") or ""), "phone": str(a.get("phone") or ""),
                 "email": str(a.get("email") or ""), "blood_group": group, "city": str(a.get("city") or ""),
                 "source": "account", "eligible_hint": None})

    for d in read_registry():
        if normalize_blood_group(d.get("Blood_Group")) != group or canonical_city(d.get("City_District")) != where:
            continue
        add({"key": f"csv:{d['Donor_ID']}",
             "name": f"{d.get('First_Name', '')} {d.get('Last_Name', '')}".strip(),
             "phone": d.get("Phone_Number", ""), "email": d.get("Email", ""), "blood_group": group,
             "city": d.get("City_District", ""), "source": "registry",
             "eligible_hint": eligible_hint(d.get("Last_Donated_Date", ""), d.get("Gender", ""))})
    return matches

# ---------------------------------------------------------------------------
# Notification and status storage
# ---------------------------------------------------------------------------


def _read_csv(path: Path, fields: list[str], key: str) -> list[dict]:
    if not path.is_file():
        return []
    rows = []
    with path.open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            if None in row or not (row.get(key) or "").strip():
                continue  # malformed line: skip it rather than break every page
            rows.append({k: (row.get(k) or "").strip() for k in fields})
    return rows


def _append_csv(path: Path, fields: list[str], rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    new_file = not path.is_file() or path.stat().st_size == 0
    with path.open("a", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        if new_file:
            writer.writeheader()
        for row in rows:
            writer.writerow({k: csv_safe(row.get(k, "")) for k in fields})


def _rewrite_csv(path: Path, fields: list[str], rows: list[dict]) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow({k: csv_safe(row.get(k, "")) for k in fields})
    os.replace(tmp, path)


def read_notifications() -> list[dict]:
    if db.enabled():
        return db.select("donor_notifications", NOTIFICATION_FIELDS)
    return _read_csv(NOTIFICATIONS_CSV, NOTIFICATION_FIELDS, "Notification_ID")


def notifications_by_request() -> dict[str, list[dict]]:
    grouped: dict[str, list[dict]] = {}
    for n in read_notifications():
        grouped.setdefault(n["Request_ID"].upper(), []).append(n)
    return grouped


def read_status_log() -> dict[str, list[dict]]:
    """Status changes per request, oldest first."""
    grouped: dict[str, list[dict]] = {}
    rows = (db.select("request_status", STATUS_FIELDS) if db.enabled()
            else _read_csv(STATUS_CSV, STATUS_FIELDS, "Request_ID"))
    for row in rows:
        grouped.setdefault(row["Request_ID"].upper(), []).append(row)
    return grouped


def log_status(request_id: str, status: str, note: str = "", by: str = "system") -> dict:
    row = {"Request_ID": request_id, "Status": status, "Note": (note or "").replace("\n", " ").strip(),
           "Updated_By": by, "Updated_At": now_iso()}
    if db.enabled():
        db.insert("request_status", STATUS_FIELDS, [row],
                  extra={"status_id": lambda r: "ST-" + uuid.uuid4().hex[:12].upper()})
        return row
    with _lock:
        _append_csv(STATUS_CSV, STATUS_FIELDS, [row])
    return row


def counts(notes: list[dict]) -> dict:
    c = {"notified": len(notes), "accepted": 0, "declined": 0, "pending": 0}
    for n in notes:
        if n["Status"] in ("accepted", "declined", "pending"):
            c[n["Status"]] += 1
    return c


def effective_status(history: list[dict], notes: list[dict], accepted: int = 0) -> str:
    """Fulfilled/Closed when the NGO said so (until reopened), otherwise what the
    donor replies say. `accepted` counts "I can donate" replies made outside the inbox
    (the request list, the WhatsApp bot), which have no accepted alert row."""
    if history and history[-1]["Status"] in FINAL_STATUSES:
        return history[-1]["Status"]
    c = counts(notes)
    if c["accepted"] or accepted:
        return "Donor accepted"
    if c["notified"]:
        return "Donors notified"
    if any(h["Status"] == "No donors found" for h in history):
        return "No donors found"
    return "New"


def request_status(request_id: str, accepted: int = 0) -> str:
    rid = request_id.upper()
    return effective_status(read_status_log().get(rid, []), notifications_by_request().get(rid, []), accepted)


def is_closed(request_id: str) -> bool:
    history = read_status_log().get(request_id.upper(), [])
    return bool(history) and history[-1]["Status"] in FINAL_STATUSES


def dispatch_request(request: dict) -> dict:
    """Notify every matching donor not yet notified for this request (safe to repeat).
    `request` is a row from the requests CSV."""
    req_id = request["Request_ID"]
    group = request.get("Blood_Group_Required", "")
    city = request.get("City_District", "")
    matches = match_donors(group, city)
    with _lock:
        existing = [n for n in read_notifications() if n["Request_ID"].upper() == req_id.upper()]
        known_keys = {n["Donor_Key"] for n in existing}
        known_phones = {phone10(n["Phone"]) for n in existing if phone10(n["Phone"])}
        new_rows = []
        for m in matches:
            if m["key"] in known_keys or (phone10(m["phone"]) and phone10(m["phone"]) in known_phones):
                continue
            hint = m["eligible_hint"]
            new_rows.append({
                "Notification_ID": f"NTF-{uuid.uuid4().hex[:10].upper()}",
                "Request_ID": req_id, "Donor_Key": m["key"], "Donor_Name": m["name"],
                "Phone": m["phone"], "Email": m["email"], "Blood_Group": m["blood_group"],
                "City": m["city"], "Source": m["source"],
                "Eligible_Hint": "" if hint is None else ("yes" if hint else "no"),
                "Status": "pending", "Note": "", "Created_At": now_iso(), "Responded_At": "",
            })
        if new_rows and db.enabled():
            db.insert("donor_notifications", NOTIFICATION_FIELDS, new_rows)
        elif new_rows:
            _append_csv(NOTIFICATIONS_CSV, NOTIFICATION_FIELDS, new_rows)
    total = len(existing) + len(new_rows)
    if new_rows:
        log_status(req_id, "Donors notified", f"{len(new_rows)} donor(s) alerted ({group}, {city})")
    elif not existing:
        log_status(req_id, "No donors found", f"No registered {group or '?'} donors in {city or '?'}")
    return {"request_id": req_id, "notified": total, "new": len(new_rows), "blood_group": group, "city": city}

# ---------------------------------------------------------------------------
# Donor inbox
# ---------------------------------------------------------------------------


def belongs_to(notification: dict, user: dict) -> bool:
    if notification["Donor_Key"] == f"user:{user.get('id')}":
        return True
    # A registry donor who later signed up with the same phone or email
    if notification["Source"] == "registry":
        p = phone10(user.get("phone"))
        e = str(user.get("email") or "").lower()
        return bool((p and phone10(notification["Phone"]) == p) or (e and notification["Email"].lower() == e))
    return False


def notifications_for_user(user: dict) -> list[dict]:
    """The user's notifications, newest first."""
    mine = [n for n in read_notifications() if belongs_to(n, user)]
    mine.sort(key=lambda n: n["Created_At"], reverse=True)
    return mine


def respond(notification_id: str, user: dict, action: str, note: str = "") -> tuple[dict, str]:
    """Record a donor's accept/decline. Returns (updated row, previous status).
    Raises NotFound (not theirs or unknown) or Conflict (closed request, already decided)."""
    if action not in ("accept", "decline"):
        raise ValueError("action must be accept or decline")
    new_status = "accepted" if action == "accept" else "declined"
    with _lock:
        rows = read_notifications()
        target = next((n for n in rows if n["Notification_ID"].upper() == notification_id.strip().upper()), None)
        if target is None or not belongs_to(target, user):
            raise NotFound("Notification not found.")
        previous = target["Status"]
        if previous == new_status:
            raise Conflict(f"You have already {new_status} this request.")
        if previous == "accepted":
            raise Conflict("You already accepted this request. Please call Blood Warriors if you can no longer donate.")
        target["Status"] = new_status
        target["Note"] = (note or "").replace("\n", " ").strip()[:300]
        target["Responded_At"] = now_iso()
        if db.enabled():
            db.query("UPDATE donor_notifications SET status = $2, note = $3, responded_at = $4 "
                     "WHERE notification_id = $1",
                     [target["Notification_ID"], target["Status"], target["Note"], target["Responded_At"]])
        else:
            _rewrite_csv(NOTIFICATIONS_CSV, NOTIFICATION_FIELDS, rows)
    return target, previous


def mark_accepted_for_request(request_id: str, user: dict, note: str = "") -> Optional[dict]:
    """A donor accepted a request from the request list: mark their alert for it (if they
    got one) as accepted too, so the inbox and the volunteer screen show the same answer.
    Returns the updated alert, or None when there was nothing to change."""
    mine = next((n for n in notifications_for_user(user)
                 if n["Request_ID"].upper() == request_id.upper()), None)
    if mine is None or mine["Status"] == "accepted":
        return None
    try:
        updated, _ = respond(mine["Notification_ID"], user, "accept", note)
    except (NotFound, Conflict):
        return None
    return updated


def whatsapp_link(phone: str, text: str) -> str:
    digits = phone10(phone)
    if len(digits) != 10:
        return ""
    return f"https://wa.me/91{digits}?text={urllib.parse.quote(text)}"


def is_recent(timestamp: str, hours: int = 24) -> bool:
    try:
        return datetime.now() - datetime.fromisoformat(timestamp) < timedelta(hours=hours)
    except (TypeError, ValueError):
        return False
