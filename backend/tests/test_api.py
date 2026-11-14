"""API rules that protect users and data (no Gemini calls: only endpoints that don't need it)."""

import csv
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

import blood_service
import main

client = TestClient(main.app)


@pytest.fixture(autouse=True)
def fresh_state(requests_csv, monkeypatch):
    main._rate_hits.clear()
    monkeypatch.setattr(main, "REQUEST_RESPONSES_CSV", requests_csv.parent / "responses.csv")
    monkeypatch.setattr(main, "VOLUNTEER_TOKEN", "")


def add_request(days_from_today: int, **overrides) -> str:
    fields = dict(blood_group_required="O-", units_required=2, hospital_name="Rainbow Hospital",
                  city_district="Hyderabad", state="Telangana", attendant_contact="9876543210",
                  patient_first_name="Ravi", component_required="Whole Blood", urgency_level="High",
                  required_by_date=(date.today() + timedelta(days=days_from_today)).isoformat())
    fields.update(overrides)
    return blood_service.save_new_request(blood_service.BloodRequestFields(**fields))


def test_contact_has_no_fake_number():
    data = client.get("/api/contact").json()
    assert data["configured"] is False and data["phone"] == ""


def test_donor_list_is_anonymous_and_flags_expired():
    open_id, past_id = add_request(3), add_request(-3)
    reqs = {r["id"]: r for r in client.get("/api/blood-requests").json()["requests"]}
    assert reqs[open_id]["expired"] is False and reqs[past_id]["expired"] is True
    assert "Ravi" not in str(reqs) and "9876543210" not in str(reqs)
    assert list(reqs)[0] == open_id  # open requests come first


def test_save_rejects_incomplete_or_garbled_requests():
    r = client.post("/api/blood-requests/save", json={"fields": {
        "blood_group_required": "B偏差", "units_required": 2, "hospital_name": "X",
        "attendant_contact": "9876543210", "required_by_date": "tomorrow"}})
    assert r.status_code == 422 and "Blood Group" in r.json()["detail"]
    assert blood_service.read_request_rows() == []


def test_save_complete_request_resolves_date():
    r = client.post("/api/blood-requests/save", json={"fields": {
        "blood_group_required": "b+ve", "units_required": 1, "hospital_name": "X",
        "attendant_contact": "+91 98765 43210", "required_by_date": "tomorrow"}})
    assert r.status_code == 200
    row = blood_service.read_request_rows()[0]
    assert row["Blood_Group_Required"] == "B+"
    assert row["Required_By_Date"] == (date.today() + timedelta(days=1)).isoformat()


def accept(req_id, phone="9000000001"):
    return client.post(f"/api/blood-requests/{req_id}/accept", json={
        "name": "Test Donor", "phone": phone, "blood_group": "O-", "consent": True})


def test_accept_counts_and_blocks_duplicates_and_expired():
    open_id, past_id = add_request(2), add_request(-1)
    assert accept(open_id).json()["accepted"] == 1
    assert accept(open_id).status_code == 409          # same phone again
    assert accept(past_id).status_code == 409          # date has passed
    assert accept("REQ-99999").status_code == 404


def test_accept_needs_consent():
    req_id = add_request(2)
    r = client.post(f"/api/blood-requests/{req_id}/accept", json={
        "name": "Test", "phone": "9000000001", "blood_group": "O-", "consent": False})
    assert r.status_code == 400


def test_accepted_names_are_formula_safe():
    req_id = add_request(2)
    client.post(f"/api/blood-requests/{req_id}/accept", json={
        "name": "=HYPERLINK(1)", "phone": "9000000003", "blood_group": "O-", "consent": True})
    with open(main.REQUEST_RESPONSES_CSV, encoding="utf-8") as f:
        assert list(csv.DictReader(f))[0]["Donor_Name"].startswith("'=")


def test_volunteer_data_needs_the_code_when_one_is_set(monkeypatch):
    req_id = add_request(2)
    assert client.get("/api/blood-requests/records").status_code == 200  # this computer, no code set
    monkeypatch.setattr(main, "VOLUNTEER_TOKEN", "secret-code")
    assert client.get("/api/blood-requests/records").status_code == 401
    assert client.get(f"/api/blood-requests/{req_id}").status_code == 401
    assert client.post("/api/blood-requests/action-card", json={"request_id": req_id}).status_code == 401
    ok = client.get("/api/blood-requests/records", headers={"X-Volunteer-Token": "secret-code"})
    assert ok.status_code == 200 and ok.json()["requests"][0]["Request_ID"] == req_id


def test_saving_is_rate_limited(monkeypatch):
    monkeypatch.setattr(main, "SAVE_LIMIT_PER_HOUR", 2)
    body = {"fields": {"blood_group_required": "A+", "units_required": 1, "hospital_name": "X",
                       "attendant_contact": "9876543210", "required_by_date": "today"}}
    codes = [client.post("/api/blood-requests/save", json=body).status_code for _ in range(3)]
    assert codes == [200, 200, 429]


def test_signed_in_user_details_fill_only_what_is_missing(monkeypatch):
    user = {"role": "patient", "name": "Sita", "phone": "+91 98765 43210", "blood_group": "O-"}
    monkeypatch.setattr(main, "optional_user", lambda auth: user if auth == "Bearer good" else None)
    empty = main.BloodRequestFields(units_required=2)

    filled = main.fill_from_account(empty, "Bearer good")
    assert (filled.attendant_name, filled.attendant_contact, filled.blood_group_required) == ("Sita", "9876543210", "O-")
    assert main.fill_from_account(empty, "") == empty
    assert main.fill_from_account(empty, "Bearer bad") == empty

    named = main.BloodRequestFields(attendant_contact="9123456780", blood_group_required="B+")
    kept = main.fill_from_account(named, "Bearer good")
    assert (kept.attendant_name, kept.attendant_contact, kept.blood_group_required) == (None, "9123456780", "B+")


def test_whatsapp_demo_runs_a_request_from_family_to_donor(monkeypatch):
    fields = main.BloodRequestFields(
        blood_group_required="B+", units_required=1, hospital_name="Rainbow Hospital",
        city_district="Hyderabad", attendant_contact="9876543210", required_by_date=date.today().isoformat())
    monkeypatch.setattr(main, "bot_extract_fields", lambda text: fields.model_copy())
    monkeypatch.setattr(main, "bot_record_response", lambda req_id, donor: True)
    client.post("/api/whatsapp-demo/reset")
    near = {"latitude": "17.49", "longitude": "78.39"}

    def say(person, text="", **extra):
        assert client.post("/api/whatsapp-demo/send", data={"person": person, "text": text, **extra}).status_code == 200

    # New people first give basic and medical details (name, age, gender, group, health questions).
    for text in ("hi", "1", "1", "2", "Anil", "30", "1", "B+", "1", "1", "1", "1"):
        say("donor", text)
    say("donor", **near)
    for text in ("1", "2", "1", "1"):  # sign up: never donated, eligible, alerts on
        say("donor", text)
    for text in ("hi", "1", "1", "1", "Ravi", "12", "1", "B+", "1", "1"):
        say("patient", text)
    say("patient", **near)
    say("patient", "1")
    say("patient", "B+ needed at Rainbow")
    say("patient", "1")
    say("volunteer", "APPROVE P1")

    messages = client.get("/api/whatsapp-demo/messages").json()["messages"]
    to = lambda person: [m["text"] for m in messages if m["person"] == person and m["from"] == "bot"]
    assert any("New blood request P1" in t for t in to("volunteer"))
    assert any("B+ needed" in t for t in to("donor"))
    assert client.get("/api/whatsapp-demo/messages", params={"since": messages[-1]["id"]}).json()["messages"] == []
    assert client.post("/api/whatsapp-demo/send", data={"person": "stranger", "text": "hi"}).status_code == 400

    client.post("/api/whatsapp-demo/reset")
    assert client.get("/api/whatsapp-demo/messages").json()["messages"] == []
