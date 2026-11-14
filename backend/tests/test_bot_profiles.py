"""bot_profiles talks to Neon over HTTPS; here the HTTP call is faked and the SQL checked."""

import pytest

import bot_profiles


class FakeResponse:
    status_code = 200

    def __init__(self, rows):
        self._rows = rows

    def json(self):
        return {"rows": self._rows}


@pytest.fixture
def neon(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:pw@ep-test.neon.tech/db?sslmode=require")
    monkeypatch.setattr(bot_profiles, "_table_ready", False)
    calls, rows = [], []

    def post(url, headers, json, timeout):
        calls.append((url, json))
        return FakeResponse(rows.pop(0) if rows else [])

    monkeypatch.setattr(bot_profiles.requests, "post", post)
    return calls, rows


def test_without_database_url_nothing_is_sent(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setattr(bot_profiles.requests, "post", lambda *a, **k: pytest.fail("should not call Neon"))
    assert bot_profiles.find("+919876500001", "patient") is None
    bot_profiles.save({"phone": "+919876500001", "role": "patient", "name": "Ravi"})
    bot_profiles.delete("+919876500001")


def test_save_upserts_by_phone_and_role(neon):
    calls, _ = neon
    bot_profiles.save({"phone": "+91 98765 00001", "role": "patient", "name": "Ravi", "age": 12,
                       "blood_group": "B+", "diagnosis": "Thalassemia"})
    url, create = calls[0]
    assert url == "https://ep-test.neon.tech/sql" and "CREATE TABLE IF NOT EXISTS bot_profiles" in create["query"]
    insert = calls[1][1]
    assert "ON CONFLICT (phone, role) DO UPDATE" in insert["query"] and "$4::int" in insert["query"]
    params = insert["params"]
    assert params[:4] == ["919876500001", "patient", "Ravi", "12"]
    assert "Thalassemia" in params and "B+" in params


def test_find_matches_last_ten_digits_and_drops_empty_columns(neon):
    calls, rows = neon
    rows.extend([[], [{"phone": "919876500001", "role": "donor", "name": "Anil", "age": "30",
                       "blood_group": "O+", "city": None}]])
    found = bot_profiles.find("whatsapp:+919876500001", "donor")
    assert found == {"phone": "919876500001", "role": "donor", "name": "Anil", "age": 30, "blood_group": "O+"}
    assert calls[1][1]["params"] == ["9876500001", "donor"]


def test_delete_removes_both_roles(neon):
    calls, _ = neon
    bot_profiles.delete("+919876500001")
    assert calls[-1][1] == {"query": "DELETE FROM bot_profiles WHERE RIGHT(phone, 10) = $1",
                            "params": ["9876500001"]}
