"""Blood request storage in the database (SQLite standing in for Neon): IDs, the one-time
import of the old CSV files, and that every server sees the same data."""

import csv
import threading
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

import blood_service as bs
import db
import main
import migrate

client = TestClient(main.app)


@pytest.fixture(autouse=True)
def database(sqlite_db, monkeypatch):
    main._rate_hits.clear()
    monkeypatch.setattr(main, "VOLUNTEER_TOKEN", "")
    return sqlite_db


def fields(**over):
    f = dict(blood_group_required="O+", units_required=2, hospital_name="Rainbow Hospital",
             city_district="Hyderabad", attendant_contact="9876543210", patient_first_name="Ravi",
             required_by_date=(date.today() + timedelta(days=2)).isoformat())
    f.update(over)
    return bs.BloodRequestFields(**f)


def write_csv(path, header, rows):
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=header)
        w.writeheader()
        w.writerows(rows)
    return path


def test_requests_are_rows_in_the_database(database):
    before = bs.PATIENT_CSV.read_bytes() if bs.PATIENT_CSV.exists() else None
    first, second = bs.save_new_request(fields()), bs.save_new_request(fields(blood_group_required="B-"))
    assert (first, second) == ("REQ-10001", "REQ-10002")
    count = database.execute("SELECT COUNT(*) FROM blood_requests").fetchone()[0]
    assert count == 2
    row = bs.find_patient_request("req-10002")
    assert row["Blood_Group_Required"] == "B-" and row["Request_Date"] == date.today().isoformat()
    assert [r["Request_ID"] for r in bs.read_request_rows()] == ["REQ-10001", "REQ-10002"]
    # nothing was written to the CSV file
    assert (bs.PATIENT_CSV.read_bytes() if bs.PATIENT_CSV.exists() else None) == before


def test_ids_stay_unique_when_saving_at_the_same_time():
    ids, errors = [], []

    def save():
        try:
            ids.append(bs.save_new_request(fields()))
        except Exception as exc:  # pragma: no cover - would fail the test below
            errors.append(exc)

    threads = [threading.Thread(target=save) for _ in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors and len(set(ids)) == 10


def test_full_flow_is_stored_in_the_database(database):
    r = client.post("/api/blood-requests/save", json={"fields": fields().model_dump()})
    req_id = r.json()["request_id"]
    # The signed-in volunteer (conftest) accepts: their account's name is recorded
    assert client.post(f"/api/blood-requests/{req_id}/accept", json={
        "blood_group": "O+", "consent": True}).status_code == 200
    client.post(f"/api/blood-requests/{req_id}/status", json={"status": "Fulfilled", "note": "done"})
    tables = {t: database.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
              for t in ("blood_requests", "request_responses", "request_status", "request_owners")}
    assert tables == {"blood_requests": 1, "request_responses": 1, "request_status": 2, "request_owners": 1}
    rec = client.get("/api/blood-requests/records").json()["requests"][0]
    assert rec["Status"] == "Fulfilled" and rec["Accepted_Donors"][0]["name"] == "Test Volunteer"
    assert rec["Accepted_Donors"][0]["role"] == "coordinator"


def test_import_copies_the_old_csv_files_once(tmp_path):
    paths = {
        "requests": write_csv(tmp_path / "req.csv", bs.FIELDNAMES, [
            {"Request_ID": "REQ-10050", "Blood_Group_Required": "A+", "Hospital_Name": "'=Odd Name",
             "City_District": "Pune", "Required_By_Date": "2026-12-01"},
            {"Request_ID": "REQ-10051", "Blood_Group_Required": "O-", "City_District": "Pune"},
            {"Request_ID": "not-an-id", "Blood_Group_Required": "O-"},
        ]),
        "responses": write_csv(tmp_path / "resp.csv", db.RESPONSE_FIELDS, [
            {"Response_ID": "RSP-1", "Request_ID": "REQ-10050", "Donor_Name": "Asha", "Phone": "9000000001"}]),
        "notifications": write_csv(tmp_path / "ntf.csv", db.NOTIFICATION_FIELDS, [
            {"Notification_ID": "NTF-1", "Request_ID": "REQ-10050", "Donor_Key": "csv:DNR-1", "Status": "pending"}]),
        "status": write_csv(tmp_path / "st.csv", ["Request_ID", "Status", "Note", "Updated_By", "Updated_At"], [
            {"Request_ID": "REQ-10050", "Status": "Donors notified", "Updated_By": "system",
             "Updated_At": "2026-11-13T10:00:00"}]),
    }
    counts = migrate.import_csv(paths)
    assert (counts["requests"], counts["responses"], counts["notifications"], counts["status"]) == (2, 1, 1, 1)
    migrate.import_csv(paths)                                   # again: nothing doubles
    assert [r["Request_ID"] for r in bs.read_request_rows()] == ["REQ-10050", "REQ-10051"]
    assert len(main.read_responses()["REQ-10050"]) == 1
    assert len(main.notifications.read_notifications()) == 1
    assert len(main.notifications.read_status_log()["REQ-10050"]) == 1
    # the spreadsheet-safety quote from the CSV is dropped
    assert bs.find_patient_request("REQ-10050")["Hospital_Name"] == "=Odd Name"
    # new requests continue after the highest imported number
    assert bs.save_new_request(fields()) == "REQ-10052"


def test_server_imports_only_into_an_empty_database(tmp_path, monkeypatch):
    sample = write_csv(tmp_path / "sample.csv", bs.FIELDNAMES, [
        {"Request_ID": "REQ-10001", "Blood_Group_Required": "A+"},
        {"Request_ID": "REQ-10002", "Blood_Group_Required": "B+"}])
    monkeypatch.setattr(migrate, "PATIENT_CSV", tmp_path / "missing.csv")
    monkeypatch.setattr(migrate, "SEED_REQUESTS_CSV", sample)
    monkeypatch.setattr(migrate, "DATA_DIR", tmp_path)
    monkeypatch.setattr(db, "on_first_ready", [migrate.import_csv_if_empty])
    db.reset_for_tests()
    assert len(bs.read_request_rows()) == 2                     # first use: sample copied in
    bs.save_new_request(fields())
    db.reset_for_tests()                                        # e.g. the server restarts
    assert len(bs.read_request_rows()) == 3                     # not imported a second time
