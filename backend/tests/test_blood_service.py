import threading
from datetime import date

import pytest

import blood_service as bs
from blood_service import BloodRequestFields
from conftest import TEST_STORE


@pytest.mark.parametrize("raw, expected", [
    ("B+", "B+"), ("b +ve", "B+"), ("B+ve", "B+"), ("O negative", "O-"), ("AB -ve", "AB-"),
    ("a pos", "A+"), ("B偏差", None), ("B setup", None), ("", None), (None, None), ("C+", None),
])
def test_normalize_blood_group(raw, expected):
    assert bs.normalize_blood_group(raw) == expected


TODAY = date(2026, 10, 23)  # a Friday


@pytest.mark.parametrize("raw, expected", [
    ("2026-10-24", "2026-10-24"),
    ("Today", "2026-10-23"),
    ("needed immediately", "2026-10-23"),
    ("tomorrow", "2026-10-24"),
    ("day after tomorrow", "2026-10-25"),
    ("in 3 days", "2026-10-26"),
    ("24/10/2026", "2026-10-24"),
    ("5-11", "2026-11-05"),
    ("urgent, by Monday", "2026-10-26"),
    ("Friday", "2026-10-23"),
    ("whenever", None),
    ("31/02/2026", None),
])
def test_normalize_date(raw, expected):
    assert bs.normalize_date(raw, today=TODAY) == expected


def test_normalize_phone():
    assert bs.normalize_phone("+91 98765-43210") == "9876543210"
    assert bs.normalize_phone("") is None


def test_csv_safe_blocks_formulas_but_keeps_phone_numbers():
    assert bs.csv_safe('=HYPERLINK("http://x","Click")').startswith("'=")
    assert bs.csv_safe("@SUM(A1)").startswith("'")
    assert bs.csv_safe("+91 98765 43210") == "+91 98765 43210"
    assert bs.csv_safe("line\nbreak") == "line break"


def complete_fields(**overrides):
    values = dict(blood_group_required="O-", units_required=2, hospital_name="Rainbow Hospital",
                  attendant_contact="9876543210", required_by_date="2026-10-24")
    values.update(overrides)
    return BloodRequestFields(**values)


def test_complete_request_is_ready():
    report = bs.validate_blood_request(complete_fields())
    assert report.is_complete and report.status == "READY FOR BROADCAST"


def test_garbled_group_or_text_date_is_not_complete():
    assert not bs.validate_blood_request(complete_fields(blood_group_required="B偏差")).is_complete
    assert not bs.validate_blood_request(complete_fields(required_by_date="Tomorrow")).is_complete


def test_finalize_cleans_values_and_uses_regex_for_garbled_group():
    fields = BloodRequestFields(blood_group_required="B偏差", required_by_date="tomorrow",
                                attendant_contact="+91 98765 43210", urgency_level="urgent")
    out = bs.finalize_fields(fields, "Need 2 units B+ve blood")
    assert out.blood_group_required == "B+"
    assert out.required_by_date and len(out.required_by_date) == 10
    assert out.attendant_contact == "9876543210"
    assert out.urgency_level == "High"


def test_fallback_parser_does_not_take_doctor_or_address_as_attendant():
    fields = bs.parse_fallback_blood_fields("Dr. Mehta advised 2 units. Address: Banjara Hills. Call Ramesh on 9876543210")
    assert fields.attendant_name == "Ramesh"
    assert fields.urgency_level is None  # not invented when the message doesn't say


def test_concurrent_saves_get_unique_ids(requests_csv):
    ids = []

    def save():
        ids.append(bs.save_new_request(complete_fields()))

    threads = [threading.Thread(target=save) for _ in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(set(ids)) == 20
    assert len(bs.read_request_rows()) == 20


@pytest.mark.skipif(TEST_STORE == "db", reason="CSV storage only")
def test_read_error_is_raised_not_reset_to_first_id(requests_csv):
    requests_csv.write_bytes(b"\xff\xfe\x00broken")
    with pytest.raises(Exception):
        bs.save_new_request(complete_fields())


def test_malformed_rows_are_skipped_and_newest_comes_first(requests_csv):
    bs.save_new_request(complete_fields())
    bs.save_new_request(complete_fields(blood_group_required="A+"))
    with open(requests_csv, "a", encoding="utf-8") as f:
        f.write("REQ-BAD,too,many," + ",".join(["x"] * 30) + "\n")
    rows = bs.read_all_patient_requests()
    assert [r["Blood_Group_Required"] for r in rows] == ["A+", "O-"]


@pytest.mark.skipif(TEST_STORE == "db", reason="CSV storage only")
def test_saved_values_are_formula_safe(requests_csv):
    bs.save_new_request(complete_fields(hospital_name="=cmd|' /C calc'!A0"))
    assert bs.read_request_rows()[0]["Hospital_Name"].startswith("'=")


def test_preview_card_has_one_rule_set():
    card = bs.generate_action_card("PREVIEW", complete_fields(), bs.validate_blood_request(complete_fields()), "hi")
    assert "90" in card.next_steps[-1] and "120" in card.next_steps[-1]
    assert "PREVIEW" in card.whatsapp_broadcast_text
