"""WhatsApp conversations from first message to donor reply, with Gemini and Twilio faked."""

import base64
import hashlib
import hmac
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

import blood_service as bs
import main
import whatsapp_bot as wb

FAMILY = "whatsapp:+919876500001"
DONOR = "whatsapp:+919876500002"
VOLUNTEER = "whatsapp:+919876500003"
TODAY = date.today().isoformat()
NEAR_RAINBOW = ("17.4900", "78.3900")
FAR_AWAY = ("19.0700", "72.8700")  # Mumbai
HOSPITALS = [
    {"name": "Rainbow Hospital", "city": "Hyderabad", "pincode": "500034", "lat": 17.4998, "lng": 78.3842, "exact": True},
    {"name": "Osmania Hospital", "city": "Hyderabad", "pincode": "500012", "lat": 17.3730, "lng": 78.4743, "exact": True},
    {"name": "Sion Hospital", "city": "Mumbai", "pincode": "400022", "lat": 19.0348, "lng": 72.8582, "exact": True},
    {"name": "City Clinic", "city": "Nagpur", "pincode": "440001", "lat": 21.1458, "lng": 79.0882, "exact": False},
]


class Harness:
    def __init__(self, store_path):
        self.time = 1_000_000.0
        self.sent = []
        self.fields = bs.BloodRequestFields()
        self.document = "Patient needs blood"
        self.responses = []
        self.bot = wb.Bot(
            wb.BotServices(
                send=lambda to, text: self.sent.append((to, text)),
                fetch_media=lambda url: b"bytes",
                read_document=lambda content, mime: self.document,
                transcribe=lambda audio, mime: "B+",
                extract_fields=lambda text: self.fields.model_copy(),
                answer=lambda text, lang: "simple explanation",
                record_response=lambda req_id, donor: self._record(req_id, donor),
                volunteers=(VOLUNTEER,),
                hospitals=HOSPITALS,
                helpline="1800000000",
                clock=lambda: self.time,
            ),
            wb.BotStore(store_path),
        )

    def _record(self, req_id, donor):
        self.responses.append((req_id, donor))
        return True

    def say(self, sender, text="", media_url="", media_type="", location=("", "")):
        self.sent.clear()
        self.bot.handle_message(sender, text, media_url, media_type, *location)
        return [text for to, text in self.sent if to == sender]

    def to(self, sender):
        return [text for to, text in self.sent if to == sender]

    def start(self, sender, language="1"):
        self.say(sender, "hi")
        self.say(sender, language)
        self.say(sender, "1")

    def start_patient(self, sender):
        """Up to the point where the bot asks for the request."""
        self.start(sender)
        self.say(sender, "1")
        self.say(sender, location=NEAR_RAINBOW)
        self.say(sender, "1")

    def submit_request(self, sender=FAMILY):
        self.full_fields()
        self.start_patient(sender)
        self.say(sender, "B+ needed")
        self.say(sender, "1")

    def tick(self, seconds):
        self.sent.clear()
        self.time += seconds
        self.bot.tick()

    def full_fields(self):
        self.fields = bs.BloodRequestFields(
            blood_group_required="B+", units_required=2, hospital_name="Rainbow Hospital",
            city_district="Hyderabad", attendant_contact="9876543210", required_by_date=TODAY,
            patient_first_name="Ravi",
        )

    def register_donor(self, sender=DONOR, group="B+", location=NEAR_RAINBOW, last="2"):
        self.start(sender)
        self.say(sender, "2")
        self.say(sender, location=location)
        self.say(sender, "1")
        self.say(sender, "Anil")
        self.say(sender, group)
        self.say(sender, "1")
        self.say(sender, last)
        self.say(sender, "1")
        return self.say(sender, "1")


@pytest.fixture
def h(tmp_path, requests_csv):
    return Harness(tmp_path / "bot.json")


def test_first_hi_shows_language_then_consent_then_menu(h):
    assert "1. English" in h.say(FAMILY, "hi")[0]
    assert "OK?" in h.say(FAMILY, "1")[0]
    menu = h.say(FAMILY, "yes")[0]
    assert "I am a patient" in menu and "I am a donor" in menu and "3." not in menu


def test_hindi_first_message_skips_language_menu(h):
    h.full_fields()
    reply = h.say(FAMILY, "मुझे B+ खून चाहिए")
    assert "क्या यह ठीक है" in reply[0]
    assert "B+" in h.say(FAMILY, "हाँ")[0]


def test_saying_no_to_consent_keeps_nothing(h):
    h.say(FAMILY, "hi")
    h.say(FAMILY, "1")
    h.say(FAMILY, "2")
    assert FAMILY not in h.bot.store.data["conversations"]


def test_photo_before_consent_is_not_read_until_consent(h):
    calls = []
    h.bot.services.read_document = lambda content, mime: calls.append(1) or "doc"
    h.say(FAMILY, "", "https://api.twilio.com/x", "image/jpeg")
    assert calls == []
    h.say(FAMILY, "1")
    assert calls == []
    h.say(FAMILY, "1")
    assert calls == [1]


def test_missing_details_are_asked_one_at_a_time(h):
    h.fields = bs.BloodRequestFields(hospital_name="Rainbow Hospital")
    h.start_patient(FAMILY)
    assert "Rainbow Hospital" in h.say(FAMILY, "need blood at rainbow")[0]
    assert "blood group" in h.say(FAMILY, "1")[0]
    assert "How many units" in h.say(FAMILY, "b +ve")[0]
    assert "city" in h.say(FAMILY, "2")[0]
    assert "mobile" in h.say(FAMILY, "Hyderabad")[0]
    assert "When" in h.say(FAMILY, "1")[0]
    assert "Is this right?" in h.say(FAMILY, "tomorrow")[0]
    assert bs.read_request_rows() == [] and not h.bot.store.data["pending"]
    assert "*P1*" in h.say(FAMILY, "1")[0]

    pending = h.bot.store.data["pending"]["P1"]["fields"]
    assert pending["blood_group_required"] == "B+"
    assert pending["attendant_contact"] == "9876500001"
    assert "APPROVE P1" in h.to(VOLUNTEER)[0]


def test_nothing_is_public_until_a_volunteer_approves(h):
    h.full_fields()
    h.start_patient(FAMILY)
    h.say(FAMILY, "B+ needed")
    h.say(FAMILY, "1")
    assert bs.read_request_rows() == []

    h.say(VOLUNTEER, "approve p1")
    assert len(bs.read_request_rows()) == 1
    family = h.to(FAMILY)
    assert "confirmed" in family[0] and "BLOOD" in family[1]


def test_reject_tells_the_family_and_saves_nothing(h):
    h.full_fields()
    h.start_patient(FAMILY)
    h.say(FAMILY, "B+ needed")
    h.say(FAMILY, "1")
    h.say(VOLUNTEER, "REJECT P1")
    assert "could not confirm" in h.to(FAMILY)[0]
    assert bs.read_request_rows() == []


def test_non_volunteer_cannot_approve(h):
    h.full_fields()
    h.start_patient(FAMILY)
    h.say(FAMILY, "B+ needed")
    h.say(FAMILY, "1")
    h.say(DONOR, "hi")
    h.say(DONOR, "APPROVE P1")
    assert bs.read_request_rows() == []


def test_conflicting_blood_groups_are_asked_not_guessed(h):
    h.fields = bs.BloodRequestFields(blood_group_required="B+", units_required=2)
    h.start_patient(FAMILY)
    h.say(FAMILY, "B+ 2 units, correction O+ not B+")
    question = h.say(FAMILY, "1")[0]
    assert "B+ / O+" in question


def test_sos_on_a_prescription_is_not_a_deadline(h):
    h.document = "Crocin syp SOS for pain"
    h.fields = bs.BloodRequestFields(hospital_name="MCH", required_by_date=TODAY, urgency_level="Critical")
    h.start(FAMILY)
    h.say(FAMILY, "", "https://api.twilio.com/x", "image/jpeg")
    assert "required_by_date" not in h.bot.store.data["conversations"][FAMILY]["draft"]


def test_past_date_is_not_accepted(h):
    h.fields = bs.BloodRequestFields(
        blood_group_required="B+", units_required=2, hospital_name="X Hospital",
        city_district="Pune", attendant_contact="9876543210")
    h.start_patient(FAMILY)
    h.say(FAMILY, "B+ needed")
    h.say(FAMILY, "1")
    assert "did not understand" in h.say(FAMILY, "25/11/2010")[0]


def test_voice_note_answers_the_current_question(h):
    h.fields = bs.BloodRequestFields(hospital_name="Rainbow Hospital")
    h.start_patient(FAMILY)
    h.say(FAMILY, "need blood")
    h.say(FAMILY, "1")
    assert "How many units" in h.say(FAMILY, "", "https://api.twilio.com/x", "audio/ogg")[0]


def test_two_bad_answers_hand_over_to_a_volunteer(h):
    h.fields = bs.BloodRequestFields(hospital_name="Rainbow Hospital")
    h.start_patient(FAMILY)
    h.say(FAMILY, "need blood")
    h.say(FAMILY, "1")
    h.say(FAMILY, "banana")
    reply = h.say(FAMILY, "banana")
    assert "volunteer" in reply[0]
    assert h.to(VOLUNTEER)


def test_donor_signup_and_compatible_alert_without_patient_details(h):
    h.register_donor()
    h.full_fields()
    h.start_patient(FAMILY)
    h.say(FAMILY, "B+ needed")
    h.say(FAMILY, "1")
    h.say(VOLUNTEER, "APPROVE P1")

    alert = h.to(DONOR)[0]
    assert "B+" in alert and "Rainbow Hospital" in alert
    assert "Ravi" not in alert and "9876543210" not in alert

    assert "volunteer" in h.say(DONOR, "1")[0]
    assert h.responses[0][1]["phone"] == "+919876500002"
    assert "Anil" in h.to(VOLUNTEER)[0]
    assert "donor has replied" in h.to(FAMILY)[0]


@pytest.mark.parametrize("group, location, last", [
    ("AB+", NEAR_RAINBOW, "2"),                                     # cannot give to B+
    ("B+", FAR_AWAY, "2"),                                          # another city
    ("B+", NEAR_RAINBOW, (date.today() - timedelta(days=10)).strftime("%d/%m/%Y")),  # donated recently
])
def test_unsuitable_donors_get_no_alert(h, group, location, last):
    h.register_donor(group=group, location=location, last=last)
    h.full_fields()
    h.start_patient(FAMILY)
    h.say(FAMILY, "B+ needed")
    h.say(FAMILY, "1")
    h.say(VOLUNTEER, "APPROVE P1")
    assert h.to(DONOR) == []


def test_stop_ends_alerts(h):
    h.register_donor()
    h.say(DONOR, "stop")
    assert h.bot.store.data["donors"][DONOR]["alerts"] is False


def test_donated_starts_the_waiting_period(h):
    h.register_donor()
    h.say(VOLUNTEER, "DONATED 9876500002")
    donor = h.bot.store.data["donors"][DONOR]
    assert donor["last_donation"] == TODAY
    assert not wb.can_donate_today(donor)
    assert "Thank you for donating" in h.to(DONOR)[0]


def test_explain_adds_the_medical_notice(h):
    h.start(FAMILY)
    h.say(FAMILY, "1")
    h.say(FAMILY, location=NEAR_RAINBOW)
    h.say(FAMILY, "2")
    reply = h.say(FAMILY, "what is thalassemia")
    assert reply[0] == "simple explanation" and "not medical advice" in reply[1]


def test_state_survives_a_restart(h, tmp_path):
    h.start(FAMILY)
    h.say(FAMILY, "2")
    assert wb.BotStore(tmp_path / "bot.json").conversation(FAMILY)["step"] == "location"


def test_failures_reach_the_user_without_crashing(h):
    h.start_patient(FAMILY)
    h.bot.services.extract_fields = lambda text: 1 / 0
    assert "went wrong" in h.say(FAMILY, "need blood")[0]


def test_shared_location_gets_the_nearest_hospital(h):
    h.start(FAMILY)
    h.say(FAMILY, "1")
    replies = h.say(FAMILY, location=NEAR_RAINBOW)
    assert "Rainbow Hospital" in replies[0] and "km" in replies[0]
    assert "I need blood" in replies[1]


@pytest.mark.parametrize("typed", ["Mumbai", "400001", "i live in mumbai"])
def test_typed_city_or_pincode_works_instead_of_sharing(h, typed):
    h.start(FAMILY)
    h.say(FAMILY, "1")
    assert "Sion Hospital" in h.say(FAMILY, typed)[0]


def test_city_level_hospital_shows_no_false_distance(h):
    h.start(FAMILY)
    h.say(FAMILY, "1")
    assert "km" not in h.say(FAMILY, "Nagpur")[0]


def test_far_hospital_is_flagged(h):
    h.start(FAMILY)
    h.say(FAMILY, "1")
    assert "far from you" in h.say(FAMILY, location=("8.5241", "76.9366"))[0]


def test_patient_with_unknown_place_can_continue_without_location(h):
    h.start(FAMILY)
    h.say(FAMILY, "1")
    assert "could not find" in h.say(FAMILY, "Atlantis")[0]
    replies = h.say(FAMILY, "Atlantis")
    assert "without your location" in replies[0] and "I need blood" in replies[1]
    assert h.to(VOLUNTEER) == []


def test_donor_with_unknown_place_goes_to_a_volunteer(h):
    h.start(DONOR)
    h.say(DONOR, "2")
    h.say(DONOR, "Atlantis")
    assert "volunteer" in h.say(DONOR, "Atlantis")[0]
    assert h.to(VOLUNTEER)


def test_nearest_hospital_can_be_chosen_with_one_reply(h):
    h.fields = bs.BloodRequestFields(blood_group_required="B+", units_required=2)
    h.start_patient(FAMILY)
    h.say(FAMILY, "need blood")
    assert "Rainbow Hospital" in h.say(FAMILY, "1")[0]
    h.say(FAMILY, "1")
    draft = h.bot.store.data["conversations"][FAMILY]["draft"]
    assert draft["hospital_name"] == "Rainbow Hospital" and draft["city_district"] == "Hyderabad"


def test_donor_near_a_hospital_in_another_city_name_still_gets_alert(h):
    # Secunderabad is not "Hyderabad", but the distance is what matters.
    h.register_donor(location=("17.44", "78.50"))
    h.bot.store.data["donors"][DONOR]["city"] = "Secunderabad"
    h.full_fields()
    h.start_patient(FAMILY)
    h.say(FAMILY, "B+ needed")
    h.say(FAMILY, "1")
    h.say(VOLUNTEER, "APPROVE P1")
    assert h.to(DONOR)


def test_shipped_hospital_list_loads():
    hospitals = wb.load_hospitals()
    assert len(hospitals) > 40 and all(6 < h["lat"] < 37 and 68 < h["lng"] < 98 for h in hospitals)


def test_donor_can_ask_questions_without_signing_up(h):
    h.start(DONOR)
    h.say(DONOR, "2")
    assert "Ask a question" in h.say(DONOR, location=NEAR_RAINBOW)[1]
    assert "question" in h.say(DONOR, "2")[0]
    reply = h.say(DONOR, "can I donate after a tattoo?")
    assert reply[0] == "simple explanation" and "blood bank" in reply[1]
    assert "report" not in reply[1]
    assert DONOR not in h.bot.store.data["donors"]
    assert "Who are you" in h.say(DONOR, "menu")[0]


def many_donors(h, count, **donor):
    for i in range(count):
        h.bot.store.data["donors"][f"whatsapp:+9198000000{i:02d}"] = {
            "name": f"Donor {i}", "lang": "en", "blood_group": "B+", "city": "Hyderabad", "gender": "male",
            "last_donation": None, "eligible": True, "alerts": True, "lat": 17.49, "lng": 78.39, **donor,
        }


def alerted(h):
    return [to for to, text in h.sent if "Can you help?" in text]


def test_alerts_go_out_in_waves_and_stop_after_the_last(h):
    many_donors(h, 25)
    h.submit_request()
    h.say(VOLUNTEER, "APPROVE P1")
    assert len(alerted(h)) == 6                      # 3 donors per unit, 2 units

    h.tick(60)
    assert alerted(h) == []                          # too soon for the next wave
    h.tick(wb.WAVE_SECONDS)
    assert len(alerted(h)) == 6
    h.tick(wb.WAVE_SECONDS)
    assert len(alerted(h)) == 6
    h.tick(wb.WAVE_SECONDS)
    assert alerted(h) == []


def test_running_out_of_donors_tells_a_volunteer(h):
    many_donors(h, 2)
    h.submit_request()
    h.say(VOLUNTEER, "APPROVE P1")
    h.tick(wb.WAVE_SECONDS)
    assert any("No more donors" in text for to, text in h.sent if to == VOLUNTEER)


def test_exact_group_and_closest_donors_are_alerted_first(h):
    many_donors(h, 3, blood_group="O+", lat=17.4998, lng=78.3842)     # compatible, very close
    many_donors(h, 1, lat=17.6, lng=78.3)                             # same group, further
    numbers = list(h.bot.store.data["donors"])
    entry = {"alerted": [], "sender": FAMILY}
    h.full_fields()
    assert h.bot._rank_donors(entry, h.fields)[0] == numbers[0]
    assert h.bot.store.data["donors"][numbers[0]]["blood_group"] == "B+"


def test_enough_donors_stops_the_alerts(h):
    many_donors(h, 25)
    h.submit_request()
    h.say(VOLUNTEER, "APPROVE P1")
    first, second, third = alerted(h)[:3]
    h.say(first, "1")
    h.say(second, "1")
    assert any("Enough donors" in text for text in h.to(FAMILY))
    assert "Enough donors" in h.say(FAMILY, "status")[0]
    assert "closed" in h.say(third, "1")[0]
    h.tick(wb.WAVE_SECONDS)
    assert alerted(h) == []


def test_family_can_check_status_and_close(h):
    h.submit_request()
    assert "waiting for a volunteer" in h.say(FAMILY, "status")[0]
    h.say(VOLUNTEER, "APPROVE P1")
    assert "0 of 2" in h.say(FAMILY, "status")[0]
    assert "closed" in h.say(FAMILY, "done")[0]
    assert "no open requests" in h.say(FAMILY, "status")[0]


def test_volunteer_can_close_a_request(h):
    many_donors(h, 25)
    h.submit_request()
    h.say(VOLUNTEER, "APPROVE P1")
    req_id = next(iter(h.bot.store.data["approved"]))
    h.say(VOLUNTEER, f"CLOSE {req_id}")
    h.tick(wb.WAVE_SECONDS)
    assert alerted(h) == []


def test_unanswered_request_nudges_volunteers_once_and_reassures_family(h):
    h.submit_request()
    h.tick(wb.VOLUNTEER_REMINDER_SECONDS)
    family = h.to(FAMILY)[0]
    assert "1800000000" in family and "108" in family
    assert "waiting 30 minutes" in h.to(VOLUNTEER)[0]
    h.tick(wb.VOLUNTEER_REMINDER_SECONDS)
    assert h.to(VOLUNTEER) == []


def test_same_request_from_another_relative_is_not_submitted_twice(h):
    h.submit_request()
    other = "whatsapp:+919876500009"
    h.start_patient(other)
    h.say(other, "B+ needed")
    assert "already have this request as *P1*" in h.say(other, "1")[0]
    assert list(h.bot.store.data["pending"]) == ["P1"]


def test_volunteer_is_told_if_hospital_is_not_on_the_list(h):
    h.full_fields()
    h.fields.hospital_name = "Unknown Nursing Home"
    h.start_patient(FAMILY)
    h.say(FAMILY, "B+ needed")
    h.say(FAMILY, "1")
    assert "In our hospital list: NO" in h.to(VOLUNTEER)[0]


def test_question_during_a_request_keeps_the_place(h):
    h.fields = bs.BloodRequestFields(hospital_name="Rainbow Hospital")
    h.start_patient(FAMILY)
    h.say(FAMILY, "need blood")
    h.say(FAMILY, "1")
    reply = h.say(FAMILY, "what is a unit?")
    assert reply[0] == "simple explanation" and "blood group" in reply[1]
    assert "How many units" in h.say(FAMILY, "B+")[0]


def test_returning_donor_gets_their_own_menu_and_can_pause(h):
    h.register_donor()
    h.say(DONOR, "2")
    assert "Welcome back, Anil" in h.to(DONOR)[-1]
    assert "Pause alerts" in h.to(DONOR)[-1]
    assert "paused" in h.say(DONOR, "3")[0]
    assert h.bot.store.data["donors"][DONOR]["alerts"] is False


def test_repeated_delivery_is_ignored(h):
    h.bot.handle_message(FAMILY, "hi", message_id="SM1")
    h.bot.handle_message(FAMILY, "1", message_id="SM1")
    assert h.bot.store.conversation(FAMILY)["step"] == "language"


def test_delete_removes_everything_and_flags_saved_requests(h):
    h.register_donor(sender=FAMILY)
    h.submit_request()
    h.say(VOLUNTEER, "APPROVE P1")
    h.say(FAMILY, "delete")
    assert "deleted" in h.say(FAMILY, "1")[-1]
    data = h.bot.store.data
    assert FAMILY not in data["donors"] and FAMILY not in data["conversations"]
    assert "remove" in h.to(VOLUNTEER)[0]
    assert all(entry["sender"] != FAMILY for entry in data["approved"].values())


def test_one_person_cannot_flood_the_bot(h):
    h.start(FAMILY)
    for _ in range(wb.MAX_MESSAGES_PER_HOUR):
        h.say(FAMILY, "hello")
    assert h.say(FAMILY, "hello") == []


def test_long_replies_are_split_for_twilio():
    parts = wb.split_message("line\n" * 1000)
    assert len(parts) > 1 and all(len(p) <= wb.MAX_MESSAGE_CHARS for p in parts)


@pytest.fixture
def twilio_env(monkeypatch):
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", "secret")
    monkeypatch.setenv("TWILIO_ACCOUNT_SID", "AC1")
    monkeypatch.setenv("TWILIO_WHATSAPP_FROM", "whatsapp:+10000000000")
    monkeypatch.setenv("WHATSAPP_WEBHOOK_URL", "https://demo.example/whatsapp")


def test_webhook_rejects_unsigned_requests(twilio_env):
    response = TestClient(main.app).post("/whatsapp", data={"From": FAMILY, "Body": "hi"})
    assert response.status_code == 403


def test_webhook_accepts_twilio_signature(twilio_env, monkeypatch):
    seen = []

    class FakeBot:
        def handle_message(self, *args):
            seen.append(args)

    monkeypatch.setattr(main, "get_whatsapp_bot", lambda: FakeBot())
    form = {"From": FAMILY, "Body": "hi"}
    payload = "https://demo.example/whatsapp" + "".join(k + form[k] for k in sorted(form))
    signature = base64.b64encode(hmac.new(b"secret", payload.encode(), hashlib.sha1).digest()).decode()

    response = TestClient(main.app).post("/whatsapp", data=form, headers={"X-Twilio-Signature": signature})
    assert response.status_code == 200
    assert seen == [(FAMILY, "hi", "", "", "", "", "")]


def test_alert_waits_for_a_donor_who_is_mid_conversation(h):
    h.register_donor()
    h.say(DONOR, "menu")
    h.say(DONOR, "1")                                # as a patient: "2" now means 2 units
    h.say(DONOR, "1")
    h.submit_request()
    h.say(VOLUNTEER, "APPROVE P1")
    assert DONOR not in alerted(h)
    h.say(DONOR, "menu")
    h.tick(60)                                       # the wave was not used up, so it retries
    assert alerted(h) == [DONOR]


def test_unanswered_alert_lets_the_donor_carry_on(h):
    h.register_donor()
    h.submit_request()
    h.say(VOLUNTEER, "APPROVE P1")
    assert "did not understand" in h.say(DONOR, "hmm")[0]
    assert "Who are you" in h.say(DONOR, "hello")[0]
    assert h.bot.store.conversation(DONOR)["step"] == "menu"


def test_failed_save_keeps_the_request_waiting(h, monkeypatch):
    h.submit_request()
    real_save = bs.save_new_request

    def broken(fields):
        raise OSError("disk full")

    monkeypatch.setattr(bs, "save_new_request", broken)
    assert "went wrong" in h.say(VOLUNTEER, "APPROVE P1")[0]
    assert "P1" in h.bot.store.data["pending"]
    monkeypatch.setattr(bs, "save_new_request", real_save)
    assert "approved as REQ-" in h.say(VOLUNTEER, "APPROVE P1")[0]


def test_request_past_its_date_stops_being_open(h):
    h.submit_request()
    h.say(VOLUNTEER, "APPROVE P1")
    entry = next(iter(h.bot.store.data["approved"].values()))
    entry["fields"]["required_by_date"] = (date.today() - timedelta(days=1)).isoformat()
    h.tick(60)
    assert entry["status"] == "expired"
    assert "no open requests" in h.say(FAMILY, "status")[0]
    h.say(FAMILY, "menu")
    h.say(FAMILY, "1")
    h.say(FAMILY, "1")
    h.say(FAMILY, "B+ needed")
    assert "reference is *P2*" in h.say(FAMILY, "1")[0]


def test_deleted_donor_is_removed_from_requests(h):
    forgotten = []
    h.bot.services.forget_responses = forgotten.append
    h.register_donor()
    h.submit_request()
    h.say(VOLUNTEER, "APPROVE P1")
    h.say(DONOR, "1")
    h.say(DONOR, "delete")
    h.say(DONOR, "1")
    entry = next(iter(h.bot.store.data["approved"].values()))
    assert DONOR not in entry["alerted"] and DONOR not in entry["accepted"]
    assert forgotten == [DONOR.removeprefix("whatsapp:")]


def test_forget_responses_drops_only_the_bots_rows_for_that_phone(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "REQUEST_RESPONSES_CSV", tmp_path / "responses.csv")
    main.record_request_response("REQ-1", "Anil", "+919876500002", "B+", note="WhatsApp")
    main.record_request_response("REQ-2", "Anil", "9876500002", "B+", note="website")
    main.record_request_response("REQ-1", "Sita", "+919876500004", "B+", note="WhatsApp")
    main.bot_forget_responses("+919876500002")
    left = {(r["Request_ID"], r["Donor_Name"]) for rows in main.read_responses().values() for r in rows}
    assert left == {("REQ-2", "Anil"), ("REQ-1", "Sita")}


def test_slow_calls_do_not_block_other_people(h):
    import threading

    others_got_in = []

    def answer(text, lang):
        other = threading.Thread(target=lambda: others_got_in.append(h.bot.store.lock.acquire(timeout=2)
                                                                      and (h.bot.store.lock.release() or True)))
        other.start()
        other.join()
        return "simple explanation"

    h.bot.services.answer = answer
    h.start_patient(FAMILY)
    h.say(FAMILY, "menu")
    h.say(FAMILY, "1")
    h.say(FAMILY, "2")
    h.say(FAMILY, "what does this report mean?")
    assert others_got_in == [True]
