"""Profile editing (PUT /api/auth/me) and re-checking a request after the missing-details form."""

from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

import auth
import main

client = TestClient(main.app)


# --- a tiny in-memory stand-in for the Neon users table -----------------------
@pytest.fixture
def users(monkeypatch):
    rows = []
    sessions = {}  # token_hash -> user id (expiry is not simulated)

    def fake_query(sql, params=None):
        p = [None if v is None else str(v) for v in (params or [])]
        q = " ".join(sql.split())
        if q.startswith(("CREATE", "ALTER")):
            return []
        if q.startswith("INSERT INTO user_sessions"):
            sessions[p[0]] = p[1]
            return []
        if q.startswith("DELETE FROM user_sessions WHERE user_id = $1 AND token_hash <> $2"):
            for h in [h for h, uid in sessions.items() if uid == p[0] and h != p[1]]:
                del sessions[h]
            return []
        if q.startswith("DELETE FROM user_sessions WHERE token_hash = $1"):
            sessions.pop(p[0], None)
            return []
        if q.startswith("DELETE FROM user_sessions"):
            return []
        if "FROM user_sessions s JOIN users u" in q:
            uid = sessions.get(p[0])
            return [u for u in rows if str(u["id"]) == uid]
        if q.startswith("SELECT id FROM users WHERE email"):
            return [{"id": u["id"]} for u in rows if u["email"] == p[0]]
        if q.startswith("INSERT INTO users"):
            role, name, email, phone, bg, addr, h, salt, city = p
            row = dict(id=len(rows) + 1, role=role, name=name, email=email, phone=phone, blood_group=bg,
                       address=addr, password_hash=h, password_salt=salt, city=city)
            rows.append(row)
            return [row]
        if "FROM users WHERE email = $1" in q:
            return [u for u in rows if u["email"] == p[0]]
        if "FROM users WHERE id = $1" in q:
            return [u for u in rows if str(u["id"]) == p[0]]
        if q.startswith("UPDATE users SET"):
            u = next(u for u in rows if str(u["id"]) == p[0])
            u.update(name=p[1], phone=p[2], blood_group=p[3], city=p[4], address=p[5],
                     password_hash=p[6], password_salt=p[7])
            return [u]
        raise AssertionError("unexpected SQL: " + q[:80])

    monkeypatch.setattr(auth, "_query", fake_query)
    monkeypatch.setattr(auth, "_table_ready", False)
    return rows


def register(**over):
    body = dict(role="donor", name="Ravi Kumar", email="ravi@example.com", phone="9876501234",
                blood_group="O+", city="Hyderabad", address="Gachibowli", password="password1")
    body.update(over)
    r = client.post("/api/auth/register", json=body)
    assert r.status_code == 201, r.text
    return {"Authorization": "Bearer " + r.json()["token"]}


def profile(**over):
    body = dict(name="Ravi K", phone="9876509999", blood_group="B+", city="Pune", address="Baner")
    body.update(over)
    return body


def test_update_profile_changes_details_but_not_email_or_role(users):
    h = register()
    r = client.put("/api/auth/me", json=profile(), headers=h)
    assert r.status_code == 200, r.text
    u = r.json()["user"]
    assert (u["name"], u["phone"], u["blood_group"], u["city"], u["address"]) == \
        ("Ravi K", "9876509999", "B+", "Pune", "Baner")
    assert u["email"] == "ravi@example.com" and u["role"] == "donor"
    assert client.get("/api/auth/me", headers=h).json()["user"]["city"] == "Pune"


def test_update_profile_validates(users):
    h = register()
    assert client.put("/api/auth/me", json=profile(blood_group="Z+"), headers=h).status_code == 422
    assert client.put("/api/auth/me", json=profile(phone="abc"), headers=h).status_code == 422
    assert client.put("/api/auth/me", json=profile(city=""), headers=h).status_code == 422
    assert client.put("/api/auth/me", json=profile()).status_code == 401          # not signed in


def test_change_password_needs_the_current_one(users):
    h = register()
    bad = client.put("/api/auth/me", json=profile(current_password="nope", new_password="newpass12"), headers=h)
    assert bad.status_code == 403
    short = client.put("/api/auth/me", json=profile(current_password="password1", new_password="short"), headers=h)
    assert short.status_code == 422
    ok = client.put("/api/auth/me", json=profile(current_password="password1", new_password="newpass12"), headers=h)
    assert ok.status_code == 200
    assert client.post("/api/auth/login", json={"email": "ravi@example.com", "password": "password1"}).status_code == 401
    assert client.post("/api/auth/login", json={"email": "ravi@example.com", "password": "newpass12"}).status_code == 200


def login(password="password1"):
    r = client.post("/api/auth/login", json={"email": "ravi@example.com", "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": "Bearer " + r.json()["token"]}


def test_new_password_signs_out_other_devices_but_not_this_one(users):
    phone = register()
    laptop = login()
    ok = client.put("/api/auth/me", json=profile(current_password="password1", new_password="newpass12"),
                    headers=phone)
    assert ok.status_code == 200
    assert client.get("/api/auth/me", headers=phone).status_code == 200
    assert client.get("/api/auth/me", headers=laptop).status_code == 401


def test_logout_ends_the_session(users):
    h = register()
    assert client.post("/api/auth/logout", headers=h).status_code == 200
    assert client.get("/api/auth/me", headers=h).status_code == 401


def test_unknown_email_and_wrong_password_look_the_same(users):
    register()
    unknown = client.post("/api/auth/login", json={"email": "nobody@example.com", "password": "password1"})
    wrong = client.post("/api/auth/login", json={"email": "ravi@example.com", "password": "wrongpass"})
    assert unknown.status_code == wrong.status_code == 401
    assert unknown.json() == wrong.json()


def test_database_errors_are_not_shown_to_users(monkeypatch):
    class Down:
        status_code = 500
        text = 'ERROR: duplicate key value violates unique constraint "users_email_key"'

    monkeypatch.setattr(auth.http_requests, "post", lambda *a, **k: Down())
    with pytest.raises(auth.HTTPException) as caught:
        auth._query("SELECT 1")
    assert "users_email_key" not in caught.value.detail
    assert "constraint" not in caught.value.detail


# --- the missing-details form ----------------------------------------------------
def test_check_marks_a_filled_in_request_ready():
    partial = {"blood_group_required": "O+", "hospital_name": "Rainbow Hospital"}
    r = client.post("/api/blood-requests/check", json={"fields": partial}).json()
    assert r["validation"]["is_complete"] is False
    assert "Units Required" in r["validation"]["missing_fields"]

    full = dict(partial, units_required=2, attendant_contact="+91 98765 43210", city_district="Hyderabad",
                required_by_date=(date.today() + timedelta(days=1)).isoformat())
    r = client.post("/api/blood-requests/check", json={"fields": full}).json()
    assert r["validation"]["is_complete"] is True
    assert r["extracted_fields"]["attendant_contact"] == "9876543210"
    assert r["saved_to_csv"] is False


def test_contact_must_be_a_mobile_number():
    fields = {"blood_group_required": "O+", "units_required": 1, "hospital_name": "X",
              "attendant_contact": "12345", "required_by_date": date.today().isoformat()}
    r = client.post("/api/blood-requests/check", json={"fields": fields}).json()
    assert r["validation"]["is_complete"] is False
    assert any("10-digit" in a for a in r["validation"]["ambiguous_fields"])
    assert client.post("/api/blood-requests/save", json={"fields": fields}).status_code == 422


def test_check_needs_an_account(monkeypatch):
    from conftest import sign_in_as
    sign_in_as(monkeypatch, None)
    assert client.post("/api/blood-requests/check", json={"fields": {}}).status_code == 401
