"""Location-based blood request alerts: matching, donor inbox, NGO tracking."""

import csv
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

import auth
import blood_service
import main
import notifications

client = TestClient(main.app)

REGISTRY_FIELDS = ["Donor_ID", "First_Name", "Last_Name", "Gender", "Blood_Group", "City_District",
                   "Phone_Number", "Email", "Last_Donated_Date", "Data_Sharing_Consent"]

# Donor accounts the fake database returns
ACCOUNTS = [
    {"id": 1, "role": "donor", "name": "Asha Account", "email": "asha@example.com", "phone": "9000000001",
     "blood_group": "O+", "city": "Bengaluru", "address": "x"},
    {"id": 2, "role": "donor", "name": "Other City", "email": "other@example.com", "phone": "9000000002",
     "blood_group": "O+", "city": "Pune", "address": "x"},
]
PATIENT = {"id": 9, "role": "patient", "name": "Pat", "email": "pat@example.com", "phone": "9000000009",
           "blood_group": "O+", "city": "Bengaluru", "address": "x"}


def write_registry(rows):
    with notifications.DONORS_CSV.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=REGISTRY_FIELDS)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in REGISTRY_FIELDS})


def donor(i, group="O+", city="Bangalore", consent="Yes", phone=None, email=None, **extra):
    return {"Donor_ID": f"DNR-{i:05d}", "First_Name": f"Reg{i}", "Last_Name": "Donor", "Gender": "Male",
            "Blood_Group": group, "City_District": city, "Phone_Number": phone or f"+91 98000000{i:02d}",
            "Email": email or f"reg{i}@example.com", "Data_Sharing_Consent": consent, **extra}


@pytest.fixture(autouse=True)
def fresh_state(requests_csv, monkeypatch):
    main._rate_hits.clear()
    monkeypatch.setattr(main, "REQUEST_RESPONSES_CSV", requests_csv.parent / "responses.csv")
    monkeypatch.setattr(main, "VOLUNTEER_TOKEN", "")
    monkeypatch.setattr(notifications, "account_lookup",
                        lambda group: [a for a in ACCOUNTS if a["blood_group"] == group])
    write_registry([
        donor(1),                                        # O+ Bangalore: match (alias of Bengaluru)
        donor(2, group="O-"),                            # wrong group
        donor(3, city="Mumbai"),                         # wrong city
        donor(4, consent="No"),                          # did not agree to be contacted
        donor(5, phone="+91 9000000001"),                # same person as account 1
        donor(6, city="Bengaluru Urban", Last_Donated_Date=date.today().isoformat()),  # match, donated today
    ])
    yield
    main.app.dependency_overrides.clear()


def sign_in(user):
    main.app.dependency_overrides[auth.require_user] = lambda: user


def save_request(**overrides):
    fields = dict(blood_group_required="O+", units_required=2, hospital_name="St John's Hospital",
                  city_district="Bengaluru", state="Karnataka", attendant_contact="9876543210",
                  patient_first_name="Ravi", component_required="Whole Blood", urgency_level="High",
                  required_by_date=(date.today() + timedelta(days=2)).isoformat())
    fields.update(overrides)
    r = client.post("/api/blood-requests/save", json={"fields": fields})
    assert r.status_code == 200, r.text
    return r.json()


def test_canonical_city():
    assert notifications.canonical_city("South Delhi") == notifications.canonical_city("Delhi")
    assert notifications.canonical_city(" bangalore ") == "bengaluru"
    assert notifications.canonical_city("Pune") != notifications.canonical_city("Mumbai")


def test_matches_exact_group_same_city_with_consent_once_per_person():
    keys = sorted(m["key"] for m in notifications.match_donors("O+", "Bengaluru"))
    assert keys == ["csv:DNR-00001", "csv:DNR-00006", "user:1"]
    hints = {m["key"]: m["eligible_hint"] for m in notifications.match_donors("O+", "Bengaluru")}
    assert hints["csv:DNR-00006"] is False                # donated today: too soon
    assert notifications.match_donors("O+", "") == []


def test_saving_a_request_alerts_donors_and_the_ngo():
    data = save_request()
    assert data["notified_donors"] == 3
    rec = client.get("/api/blood-requests/records").json()["requests"][0]
    assert rec["Status"] == "Donors notified" and rec["Is_New"] is True
    assert rec["Notifications"]["pending"] == 3
    links = [d["whatsapp"] for d in rec["Notifications"]["donors"]]
    assert all(l.startswith("https://wa.me/91") for l in links)
    assert "9876543210" not in links[0]                   # the patient's phone is not in the message


def test_no_matching_donors_is_flagged():
    data = save_request(blood_group_required="AB-")
    assert data["notified_donors"] == 0
    rec = client.get("/api/blood-requests/records").json()["requests"][0]
    assert rec["Status"] == "No donors found"


def test_database_down_still_saves_and_uses_registry(monkeypatch):
    def broken(group):
        raise RuntimeError("db down")
    monkeypatch.setattr(notifications, "account_lookup", broken)
    assert save_request()["notified_donors"] == 3         # registry donors 1, 5 (now unique) and 6


def test_renotify_only_adds_new_donors():
    req_id = save_request()["request_id"]
    r = client.post(f"/api/blood-requests/{req_id}/notify").json()
    assert r["new"] == 0 and r["notified"] == 3
    ACCOUNTS.append({"id": 3, "role": "donor", "name": "Late Signup", "email": "late@example.com",
                     "phone": "9000000003", "blood_group": "O+", "city": "Bangalore", "address": "x"})
    try:
        r = client.post(f"/api/blood-requests/{req_id}/notify").json()
    finally:
        ACCOUNTS.pop()
    assert r["new"] == 1 and r["notified"] == 4


def test_donor_inbox_accept_and_decline():
    req_id = save_request()["request_id"]
    sign_in(ACCOUNTS[0])
    inbox = client.get("/api/donor/notifications").json()
    assert inbox["pending"] == 1
    item = inbox["notifications"][0]
    assert item["hospital"] == "St John's Hospital" and item["request_id"] == req_id
    assert "Ravi" not in str(inbox) and "9876543210" not in str(inbox)

    r = client.post(f"/api/donor/notifications/{item['id']}/respond", json={"action": "accept"})
    assert r.status_code == 200 and r.json()["accepted"] == 1
    assert client.post(f"/api/donor/notifications/{item['id']}/respond", json={"action": "accept"}).status_code == 409
    assert client.post(f"/api/donor/notifications/{item['id']}/respond", json={"action": "decline"}).status_code == 409

    rec = client.get("/api/blood-requests/records").json()["requests"][0]
    assert rec["Status"] == "Donor accepted"
    assert rec["Notifications"]["accepted"] == 1
    assert rec["Accepted_Donors"][0]["name"] == "Asha Account"   # also in the existing accept list


def test_registry_donor_who_signed_up_sees_their_alert():
    save_request()
    reg1 = {"id": 50, "role": "donor", "name": "Reg1", "email": "reg1@example.com", "phone": "1111111111",
            "blood_group": "O+", "city": "Bengaluru", "address": "x"}
    sign_in(reg1)
    item = client.get("/api/donor/notifications").json()["notifications"][0]
    r = client.post(f"/api/donor/notifications/{item['id']}/respond", json={"action": "decline", "note": "travelling"})
    assert r.status_code == 200 and r.json()["status"] == "declined"
    # changing their mind later is allowed
    r = client.post(f"/api/donor/notifications/{item['id']}/respond", json={"action": "accept"})
    assert r.status_code == 200 and r.json()["status"] == "accepted"


def test_cannot_answer_someone_elses_alert():
    save_request()
    sign_in(ACCOUNTS[0])
    mine = client.get("/api/donor/notifications").json()["notifications"][0]
    sign_in(ACCOUNTS[1])
    assert client.get("/api/donor/notifications").json()["notifications"] == []
    r = client.post(f"/api/donor/notifications/{mine['id']}/respond", json={"action": "accept"})
    assert r.status_code == 404
    sign_in(PATIENT)
    assert client.get("/api/donor/notifications").status_code == 403


def test_inbox_needs_sign_in():
    assert client.get("/api/donor/notifications").status_code == 401


def test_ngo_closes_request():
    req_id = save_request()["request_id"]
    r = client.post(f"/api/blood-requests/{req_id}/status", json={"status": "Fulfilled", "note": "2 units given"})
    assert r.json()["status"] == "Fulfilled"
    assert req_id not in [x["id"] for x in client.get("/api/blood-requests").json()["requests"]]

    sign_in(ACCOUNTS[0])
    item = client.get("/api/donor/notifications").json()["notifications"][0]
    assert item["closed"] is True
    assert client.post(f"/api/donor/notifications/{item['id']}/respond", json={"action": "accept"}).status_code == 409
    assert client.post(f"/api/blood-requests/{req_id}/notify").status_code == 409

    client.post(f"/api/blood-requests/{req_id}/status", json={"status": "Open"})
    assert client.get("/api/blood-requests/records?status=Donors notified").json()["count"] == 1


def test_ngo_actions_need_a_volunteer(monkeypatch):
    req_id = save_request()["request_id"]
    from conftest import sign_in_as
    sign_in_as(monkeypatch, ACCOUNTS[0])                  # a donor, not a volunteer
    monkeypatch.setattr(main, "VOLUNTEER_TOKEN", "secret-code")
    assert client.post(f"/api/blood-requests/{req_id}/status", json={"status": "Closed"}).status_code == 401
    assert client.post(f"/api/blood-requests/{req_id}/notify").status_code == 401
    ok = client.post(f"/api/blood-requests/{req_id}/status", json={"status": "Closed"},
                     headers={"X-Volunteer-Token": "secret-code"})
    assert ok.status_code == 200


# --- one "I can donate" shows up everywhere -------------------------------------------

def accept_from_list(req_id, user, monkeypatch):
    from conftest import sign_in_as
    sign_in_as(monkeypatch, user)
    r = client.post(f"/api/blood-requests/{req_id}/accept", json={"consent": True})
    assert r.status_code == 200, r.text
    from conftest import VOLUNTEER
    sign_in_as(monkeypatch, VOLUNTEER)
    return r.json()


def test_accepting_from_the_request_list_updates_inbox_and_volunteer_screen(monkeypatch):
    req_id = save_request()["request_id"]
    accept_from_list(req_id, ACCOUNTS[0], monkeypatch)

    sign_in(ACCOUNTS[0])
    item = client.get("/api/donor/notifications").json()["notifications"][0]
    assert item["status"] == "accepted" and item["accepted"] == 1   # the inbox agrees

    rec = client.get("/api/blood-requests/records").json()["requests"][0]
    assert rec["Status"] == "Donor accepted"
    assert rec["Notifications"]["accepted"] == 1
    assert [d["name"] for d in rec["Accepted_Donors"]] == ["Asha Account"]

    # Answering the (now accepted) alert again is refused, and nothing is counted twice
    r = client.post(f"/api/donor/notifications/{item['id']}/respond", json={"action": "accept"})
    assert r.status_code == 409
    assert len(main.read_responses()[req_id.upper()]) == 1


def test_acceptance_without_an_alert_still_changes_the_status(monkeypatch):
    """Someone who was not alerted (another city) accepts from the list."""
    req_id = save_request()["request_id"]
    accept_from_list(req_id, ACCOUNTS[1], monkeypatch)
    rec = client.get("/api/blood-requests/records").json()["requests"][0]
    assert rec["Status"] == "Donor accepted" and rec["Notifications"]["accepted"] == 0


# --- patients follow their own requests ------------------------------------------------

@pytest.fixture
def owners_file(requests_csv, monkeypatch):
    monkeypatch.setattr(main, "REQUEST_OWNERS_CSV", requests_csv.parent / "owners.csv")


def save_as(user, monkeypatch, **overrides):
    from conftest import sign_in_as, VOLUNTEER
    sign_in_as(monkeypatch, user)
    data = save_request(**overrides)
    sign_in_as(monkeypatch, VOLUNTEER)
    return data["request_id"]


def test_patient_sees_their_requests_and_who_accepted_without_donor_details(owners_file, monkeypatch):
    mine = save_as(PATIENT, monkeypatch, attendant_contact="9876501111")
    save_as(dict(PATIENT, id=10, phone="9000000010"), monkeypatch)    # someone else's request
    accept_from_list(mine, ACCOUNTS[0], monkeypatch)

    sign_in(PATIENT)
    data = client.get("/api/my-requests").json()
    assert [r["id"] for r in data["requests"]] == [mine]
    r = data["requests"][0]
    assert r["status"] == "Donor accepted" and r["accepted"] == 1 and r["donors_notified"] == 3
    assert r["offers"][0]["blood_group"] == "O+" and r["offers"][0]["accepted_at"]
    # Never the donor's name, phone or email
    text = str(data)
    for private in ("Asha", "9000000001", "asha@example.com", "Reg1", "9800000001"):
        assert private not in text


def test_older_requests_are_matched_by_the_contact_number(owners_file):
    # Saved straight into storage, like requests made before owners were recorded
    req_id = blood_service.save_new_request(blood_service.BloodRequestFields(
        blood_group_required="O+", units_required=1, hospital_name="X", city_district="Bengaluru",
        attendant_contact="9000000009", required_by_date=(date.today() + timedelta(days=1)).isoformat()))
    blood_service.save_new_request(blood_service.BloodRequestFields(
        blood_group_required="O+", units_required=1, hospital_name="Y", city_district="Bengaluru",
        attendant_contact="9876543210", required_by_date=(date.today() + timedelta(days=1)).isoformat()))
    sign_in(PATIENT)
    assert [r["id"] for r in client.get("/api/my-requests").json()["requests"]] == [req_id]


def test_my_requests_needs_sign_in():
    assert client.get("/api/my-requests").status_code in (401, 503)
