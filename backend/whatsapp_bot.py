"""WhatsApp bot for patients, donors and volunteers (Twilio Sandbox demo).

Everything people say arrives through handle_message(). The conversation for each phone
number is a small state machine stored in data/whatsapp_bot.json (gitignored: it holds
real phone numbers), so a server restart does not lose anyone's place.

Nothing reaches donors or the public request list until a volunteer replies APPROVE.
Donors never receive the patient's name or the family's phone number.
"""

import base64
import csv
import hashlib
import hmac
import json
import logging
import math
import os
import re
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable, Optional

import requests

try:
    from backend import blood_service as bs
except ImportError:
    import blood_service as bs

logger = logging.getLogger("uvicorn.error")

TWILIO_API = "https://api.twilio.com/2010-04-01/Accounts"
MAX_MESSAGE_CHARS = 1500  # Twilio rejects WhatsApp bodies over 1600 characters
MAX_MEDIA_BYTES = 10 * 1024 * 1024
MAX_FAILS = 2
MAX_UNITS = 20
WAVE_SIZE = 3           # donors alerted per unit needed, in each wave
MAX_WAVES = 3
WAVE_SECONDS = 15 * 60  # wait this long for replies before alerting the next donors
VOLUNTEER_REMINDER_SECONDS = 30 * 60
MAX_MESSAGES_PER_HOUR = 40
DONOR_RADIUS_KM = 50    # donors further than this from the hospital get no alert
FAR_HOSPITAL_KM = 100   # beyond this, tell people the nearest hospital is far away
HOSPITALS_CSV = Path(os.getenv("HOSPITALS_CSV", Path(__file__).resolve().parent / "hospitals.csv"))
DONATION_GAP_DAYS = {"male": 90, "female": 120}  # same rule as blood_service.DONOR_RULES
# A donor's "1" or "2" only means yes/no to an alert when they are not in the middle of
# something else; busy donors are left for the next wave.
ALERT_READY_STEPS = {"new", "menu", "donor_menu", "patient_menu", "explain_input"}

# Asked in this order; donors are matched on city, so the bot needs it too.
REQUIRED_FIELDS = (
    "blood_group_required",
    "units_required",
    "hospital_name",
    "city_district",
    "attendant_contact",
    "required_by_date",
)
# Kept after a request so the next one can reuse them: thalassemia families ask again and again.
SAVED_FIELDS = ("blood_group_required", "hospital_name", "city_district", "attendant_contact")

TEXT = {
    "en": {
        "consent": "We use your details and location only to arrange blood and support. Is that OK?\n1. Yes\n2. No",
        "consent_no": "No problem. We have not kept your details. Send a message any time to start again.",
        "menu": "Who are you?\n1. I am a patient\n2. I am a donor\n\nType *menu* to come back here, or *help* for a person.",
        "ask_location": "Where are you? Tap 📎, choose *Location*, then send your current location.\nOr type your city or pincode.",
        "location_unknown": "I could not find that place. Please send your location, or type a nearby big city.",
        "no_location": "OK, we will continue without your location.",
        "nearest": "Nearest hospital in our network:\n*{name}*, {city}{distance}",
        "nearest_far": "This is far from you. Type *help* to talk to a volunteer.",
        "patient_menu": "How can we help?\n1. I need blood\n2. Explain my report\n3. My reminders",
        "use_nearest": "Or send 1 for {name}.",
        "donor_menu": "How can we help?\n1. Sign up to donate\n2. Ask a question",
        "ask_doubt": "What is your question about donating blood? Type it or send a voice note.",
        "doubt_more": "The blood bank makes the final check on who can donate.\n\nAsk another question, or type *menu*.",
        "donor_home": "Welcome back, {name}.\n1. Update my details\n2. Ask a question\n3. {toggle}",
        "turn_off": "Pause alerts",
        "turn_on": "Turn alerts on",
        "alerts_paused": "Alerts are paused. You can turn them on from the menu.",
        "still_waiting": "We are still confirming your request {ref}.",
        "helpline": "You can also call Blood Warriors on {phone}.",
        "status_none": "You have no open requests.",
        "status_pending": "{ref}: waiting for a volunteer to confirm.",
        "status_open": "{req_id}: confirmed. {accepted} of {units} donor(s) found so far.",
        "filled": "Enough donors have replied for {req_id}. A volunteer will arrange the next steps.",
        "closed": "Request {req_id} is closed. We will stop contacting donors.",
        "duplicate": "We already have this request as *{ref}*. Type *status* to check it.",
        "ask_delete": "Delete your details from this bot? Any open requests will be cancelled.\n1. Yes, delete\n2. No",
        "deleted": "Your details have been deleted. A volunteer will remove any saved request.",
        "too_many": "You have sent a lot of messages. Please wait a while, or call 108 in an emergency.",
        "not_understood": "Sorry, I did not understand. Please try again.",
        "handover": "A volunteer will contact you soon.",
        "reading": "Reading it now. This can take a minute.",
        "unreadable": "I could not read that. Please send a clearer photo, or type the details.",
        "error": "Sorry, something went wrong. Please try again, or type *help*.",
        "stop": "You will not get any more donation alerts. Thank you for your support.",
        "emergency": "If the patient is in danger, call 108 or go to the nearest hospital now.",
        "ask_request": "Send a photo of the doctor's slip, or type or speak the details.",
        "understood": "I understood:\n{summary}\n\nIs this right?\n1. Yes\n2. Change something",
        "ask_change": "What should I change? For example: 3 units, or Apollo Hospital.",
        "use_saved": "Use your saved details?\n{summary}\n\n1. Yes\n2. No",
        "use_account": "We found your Blood Warriors account:\n- Name: {name}\n- Blood group: {group}\n\nUse these details?\n1. Yes\n2. No",
        "nothing_found": "I could not find any blood request details in that.",
        "blood_group_required": "Which blood group is needed? For example: B+ or O-",
        "conflict": "I see more than one blood group ({options}). Which one is correct?",
        "units_required": "How many units are needed? Send a number.",
        "hospital_name": "Which hospital is the patient in?",
        "city_district": "Which city or district is the hospital in?",
        "attendant_contact": "Which mobile number should we call?\n1. Use this WhatsApp number\nOr send a 10-digit number.",
        "required_by_date": "When is the blood needed? For example: today, tomorrow or 25/12/2026",
        "submitted": "Thank you. Your reference is *{ref}*. A volunteer will call you to confirm.",
        "approved": "Your request is confirmed as *{req_id}*. We are contacting donors. You can share this message:",
        "rejected": "We could not confirm request {ref}. A volunteer will contact you.",
        "donor_found": "A donor has replied for {req_id}. A volunteer will connect you.",
        "donor_name": "Thank you for offering to donate. What is your name?",
        "donor_group": "What is your blood group? For example: B+ or O-\nIf you do not know, type *help*.",
        "donor_gender": "Are you:\n1. Male\n2. Female",
        "donor_last": "When did you last donate blood? Send a date such as 25/06/2026.\nIf you never donated, send 2.",
        "donor_check": "Is all of this true for you?\n- Age 18 to 65\n- Weight at least 45 kg\n- Feeling well today\n\n1. Yes\n2. No or not sure",
        "donor_maybe": "You may be able to donate. The blood bank makes the final check.",
        "donor_wait": "You may be able to donate again after {date}. The blood bank makes the final check.",
        "donor_not_now": "Thank you. You may not be able to donate right now. The blood bank or a volunteer can advise you.",
        "donor_alerts": "Can we message you when someone near you needs your blood group?\n1. Yes\n2. Not now",
        "alerts_on": "Thank you. We will message you when you are needed. Type *stop* to end alerts.",
        "alerts_off": "OK, we will not send alerts. Thank you.",
        "alert": "🩸 {group} needed, {units} unit(s), {hospital}, {city}, by {date}. Can you help?\n1. Yes, I can\n2. Not today",
        "alert_yes": "Thank you! A volunteer will call you with the time and place.",
        "alert_no": "Thank you for replying.",
        "alert_closed": "Thank you, but this request is closed or you have already replied.",
        "welcome_back": "Welcome back, {name}.",
        "profile_intro_patient": "First, a few details about the patient. This takes a minute.",
        "profile_intro_donor": "First, a few details about you. This takes a minute.",
        "profile_saved": "Thank you, your details are saved.",
        "p_name": "What is the patient's full name?",
        "d_name": "What is your full name?",
        "p_age": "How old is the patient? Send a number.",
        "d_age": "How old are you? Send a number.",
        "p_gender": "Is the patient:\n1. Male\n2. Female\n3. Other",
        "d_gender": "Are you:\n1. Male\n2. Female\n3. Other",
        "p_group": "What is the patient's blood group? For example: B+ or O-\nIf you do not know, send 0.",
        "d_group": "What is your blood group? For example: B+ or O-\nIf you do not know, send 0.",
        "p_condition": "What is the patient's main health condition?\n1. Thalassemia\n2. Sickle cell disease\n3. Cancer or chemotherapy\nOr type it.",
        "p_other": "Any other health problems or allergies?\n1. None\nOr type them.",
        "d_conditions": "Do you have a long-term illness such as heart disease, diabetes on insulin, epilepsy or cancer?\n1. No\nOr type which one.",
        "d_infections": "Have you ever tested positive for HIV, hepatitis B or C, or syphilis?\n1. No\n2. Yes",
        "d_recent": "In the last 6 months, have you had surgery, a tattoo or piercing, malaria, jaundice or a serious illness?\n1. No\nOr type what.",
        "d_meds": "Do you take any medicines regularly?\n1. No\nOr type which.",
        "thanks_donated": "Thank you for donating. You may be able to donate again after {date}.",
        "ask_explain": "Send a photo of your report, or type your question.",
        "explain_more": "This is not medical advice. Please ask your doctor.\n\nSend another report or question, or type *menu*.",
        "reminders_list": "*Your reminders*\n{items}",
        "reminders_none": "You have no reminders yet.",
        "reminders_menu": "What would you like to do?\n1. Add a reminder\n2. Clear all reminders\n3. Back to the menu",
        "r_what": "What should I remind you about? For example: Folvite tablet, or Thalassemia OPD visit.",
        "r_repeat": "How often?\n1. Every day\n2. Once, on a date\n3. Every few weeks",
        "r_weeks": "Every how many weeks? Send a number, for example 3.",
        "r_date": "On which date? For example: tomorrow, or 25/12/2026",
        "r_time": "At what time? For example: 8 am, or 17:30",
        "r_saved_daily": "Done. I will remind you about *{what}* every day at {time}.",
        "r_saved_once": "Done. I will remind you about *{what}* on {date} at {time}, and the evening before.",
        "r_saved_weeks": "Done. I will remind you about *{what}* every {weeks} weeks from {date} at {time}, and the evening before each time.",
        "r_cleared": "All your reminders are cleared.",
        "r_due_daily": "Reminder: *{what}* ({time}).\nTake only as your doctor advised.",
        "r_due_today": "Reminder: *{what}* today at {time}.",
        "r_due_tomorrow": "Reminder: *{what}* tomorrow at {time}.",
        "r_offer": "The report mentions *{what}* on {date}. Shall I remind you the evening before and on the day?\n1. Yes\n2. No",
        "r_off": "OK, no reminder.",
        "r_item_daily": "- {what}: every day at {time}",
        "r_item_once": "- {what}: {date} at {time}",
        "r_item_weeks": "- {what}: every {weeks} weeks, next {date} at {time}",
    },
    "hi": {
        "consent": "हम आपकी जानकारी और लोकेशन सिर्फ़ रक्त और सहायता की व्यवस्था के लिए इस्तेमाल करते हैं। क्या यह ठीक है?\n1. हाँ\n2. नहीं",
        "consent_no": "कोई बात नहीं। हमने आपकी जानकारी नहीं रखी है। दोबारा शुरू करने के लिए कभी भी संदेश भेजें।",
        "menu": "आप कौन हैं?\n1. मैं मरीज़ हूँ\n2. मैं रक्तदाता हूँ\n\nयहाँ लौटने के लिए *menu* और किसी व्यक्ति से बात के लिए *help* लिखें।",
        "ask_location": "आप कहाँ हैं? 📎 दबाएँ, *Location* चुनें और अपनी मौजूदा लोकेशन भेजें।\nया अपना शहर या पिनकोड लिखें।",
        "location_unknown": "मुझे यह जगह नहीं मिली। कृपया अपनी लोकेशन भेजें या पास का बड़ा शहर लिखें।",
        "no_location": "ठीक है, हम बिना लोकेशन के आगे बढ़ते हैं।",
        "nearest": "हमारे नेटवर्क का सबसे नज़दीकी अस्पताल:\n*{name}*, {city}{distance}",
        "nearest_far": "यह आपसे दूर है। स्वयंसेवक से बात करने के लिए *help* लिखें।",
        "patient_menu": "हम कैसे मदद करें?\n1. मुझे खून चाहिए\n2. मेरी रिपोर्ट समझाएँ\n3. मेरे रिमाइंडर",
        "use_nearest": "या {name} के लिए 1 भेजें।",
        "donor_menu": "हम कैसे मदद करें?\n1. रक्तदान के लिए नाम लिखवाएँ\n2. सवाल पूछें",
        "ask_doubt": "रक्तदान के बारे में आपका क्या सवाल है? लिखें या बोलकर भेजें।",
        "doubt_more": "कौन रक्तदान कर सकता है, इसकी अंतिम जाँच रक्त बैंक करता है।\n\nदूसरा सवाल पूछें या *menu* लिखें।",
        "donor_home": "फिर से स्वागत है, {name}।\n1. मेरी जानकारी बदलें\n2. सवाल पूछें\n3. {toggle}",
        "turn_off": "संदेश रोकें",
        "turn_on": "संदेश चालू करें",
        "alerts_paused": "संदेश रोक दिए गए हैं। आप मेनू से इन्हें चालू कर सकते हैं।",
        "still_waiting": "हम अभी आपके अनुरोध {ref} की पुष्टि कर रहे हैं।",
        "helpline": "आप ब्लड वॉरियर्स को {phone} पर भी कॉल कर सकते हैं।",
        "status_none": "आपका कोई खुला अनुरोध नहीं है।",
        "status_pending": "{ref}: स्वयंसेवक की पुष्टि का इंतज़ार है।",
        "status_open": "{req_id}: पक्का। अब तक {units} में से {accepted} रक्तदाता मिले।",
        "filled": "{req_id} के लिए पर्याप्त रक्तदाताओं ने जवाब दिया है। एक स्वयंसेवक आगे की व्यवस्था करेगा।",
        "closed": "अनुरोध {req_id} बंद कर दिया गया है। हम रक्तदाताओं से संपर्क बंद कर देंगे।",
        "duplicate": "यह अनुरोध पहले से *{ref}* के रूप में दर्ज है। देखने के लिए *status* लिखें।",
        "ask_delete": "क्या इस बॉट से आपकी जानकारी हटा दें? आपके खुले अनुरोध रद्द हो जाएँगे।\n1. हाँ, हटाएँ\n2. नहीं",
        "deleted": "आपकी जानकारी हटा दी गई है। कोई सहेजा गया अनुरोध स्वयंसेवक हटा देगा।",
        "too_many": "आपने बहुत संदेश भेजे हैं। कृपया थोड़ा रुकें, या आपात स्थिति में 108 पर कॉल करें।",
        "not_understood": "माफ़ कीजिए, मैं समझ नहीं पाया। कृपया फिर से कोशिश करें।",
        "handover": "एक स्वयंसेवक जल्द ही आपसे संपर्क करेगा।",
        "reading": "अभी पढ़ रहे हैं। इसमें एक मिनट लग सकता है।",
        "unreadable": "मैं इसे पढ़ नहीं पाया। कृपया साफ़ फ़ोटो भेजें या विवरण लिखें।",
        "error": "माफ़ कीजिए, कुछ गड़बड़ हो गई। कृपया फिर से कोशिश करें या *help* लिखें।",
        "stop": "अब आपको रक्तदान के संदेश नहीं मिलेंगे। आपके सहयोग के लिए धन्यवाद।",
        "emergency": "अगर मरीज़ की जान को खतरा है तो अभी 108 पर कॉल करें या नज़दीकी अस्पताल जाएँ।",
        "ask_request": "डॉक्टर की पर्ची की फ़ोटो भेजें, या विवरण लिखें या बोलकर भेजें।",
        "understood": "मैंने यह समझा:\n{summary}\n\nक्या यह सही है?\n1. हाँ\n2. कुछ बदलना है",
        "ask_change": "क्या बदलना है? जैसे: 3 यूनिट, या अपोलो अस्पताल।",
        "use_saved": "क्या आपकी सेव की हुई जानकारी इस्तेमाल करें?\n{summary}\n\n1. हाँ\n2. नहीं",
        "use_account": "हमें आपका ब्लड वॉरियर्स खाता मिला:\n- नाम: {name}\n- ब्लड ग्रुप: {group}\n\nक्या यही जानकारी इस्तेमाल करें?\n1. हाँ\n2. नहीं",
        "nothing_found": "मुझे इसमें रक्त अनुरोध का कोई विवरण नहीं मिला।",
        "blood_group_required": "कौन सा ब्लड ग्रुप चाहिए? जैसे: B+ या O-",
        "conflict": "मुझे एक से ज़्यादा ब्लड ग्रुप दिखे ({options})। सही कौन सा है?",
        "units_required": "कितने यूनिट चाहिए? संख्या भेजें।",
        "hospital_name": "मरीज़ किस अस्पताल में है?",
        "city_district": "अस्पताल किस शहर या ज़िले में है?",
        "attendant_contact": "हम किस मोबाइल नंबर पर कॉल करें?\n1. यही व्हाट्सऐप नंबर\nया 10 अंकों का नंबर भेजें।",
        "required_by_date": "खून कब तक चाहिए? जैसे: आज, कल या 25/12/2026",
        "submitted": "धन्यवाद। आपका संदर्भ नंबर *{ref}* है। पुष्टि के लिए एक स्वयंसेवक आपको कॉल करेगा।",
        "approved": "आपका अनुरोध *{req_id}* के रूप में पक्का हो गया है। हम रक्तदाताओं से संपर्क कर रहे हैं। आप यह संदेश साझा कर सकते हैं:",
        "rejected": "हम अनुरोध {ref} की पुष्टि नहीं कर पाए। एक स्वयंसेवक आपसे संपर्क करेगा।",
        "donor_found": "{req_id} के लिए एक रक्तदाता ने जवाब दिया है। एक स्वयंसेवक आपको जोड़ेगा।",
        "donor_name": "रक्तदान की पेशकश के लिए धन्यवाद। आपका नाम क्या है?",
        "donor_group": "आपका ब्लड ग्रुप क्या है? जैसे: B+ या O-\nअगर पता नहीं है तो *help* लिखें।",
        "donor_gender": "आप हैं:\n1. पुरुष\n2. महिला",
        "donor_last": "आपने पिछली बार कब रक्तदान किया था? तारीख भेजें, जैसे 25/06/2026।\nअगर कभी नहीं किया तो 2 भेजें।",
        "donor_check": "क्या यह सब आप पर लागू होता है?\n- उम्र 18 से 65 साल\n- वज़न कम से कम 45 किलो\n- आज तबीयत ठीक है\n\n1. हाँ\n2. नहीं या पक्का नहीं",
        "donor_maybe": "आप शायद रक्तदान कर सकते हैं। अंतिम जाँच रक्त बैंक करेगा।",
        "donor_wait": "आप शायद {date} के बाद फिर रक्तदान कर सकते हैं। अंतिम जाँच रक्त बैंक करेगा।",
        "donor_not_now": "धन्यवाद। शायद आप अभी रक्तदान नहीं कर सकते। रक्त बैंक या स्वयंसेवक आपको सलाह दे सकते हैं।",
        "donor_alerts": "जब आपके पास किसी को आपके ब्लड ग्रुप की ज़रूरत हो, क्या हम आपको संदेश भेजें?\n1. हाँ\n2. अभी नहीं",
        "alerts_on": "धन्यवाद। ज़रूरत पड़ने पर हम आपको संदेश भेजेंगे। बंद करने के लिए *stop* लिखें।",
        "alerts_off": "ठीक है, हम संदेश नहीं भेजेंगे। धन्यवाद।",
        "alert": "🩸 {group} चाहिए, {units} यूनिट, {hospital}, {city}, {date} तक। क्या आप मदद कर सकते हैं?\n1. हाँ\n2. आज नहीं",
        "alert_yes": "धन्यवाद! एक स्वयंसेवक समय और जगह बताने के लिए आपको कॉल करेगा।",
        "alert_no": "जवाब देने के लिए धन्यवाद।",
        "alert_closed": "धन्यवाद, लेकिन यह अनुरोध बंद हो चुका है या आप पहले ही जवाब दे चुके हैं।",
        "welcome_back": "फिर से स्वागत है, {name}।",
        "profile_intro_patient": "पहले मरीज़ के बारे में कुछ जानकारी। इसमें एक मिनट लगेगा।",
        "profile_intro_donor": "पहले आपके बारे में कुछ जानकारी। इसमें एक मिनट लगेगा।",
        "profile_saved": "धन्यवाद, आपकी जानकारी सेव हो गई है।",
        "p_name": "मरीज़ का पूरा नाम क्या है?",
        "d_name": "आपका पूरा नाम क्या है?",
        "p_age": "मरीज़ की उम्र कितनी है? एक संख्या भेजें।",
        "d_age": "आपकी उम्र कितनी है? एक संख्या भेजें।",
        "p_gender": "मरीज़ हैं:\n1. पुरुष\n2. महिला\n3. अन्य",
        "d_gender": "आप हैं:\n1. पुरुष\n2. महिला\n3. अन्य",
        "p_group": "मरीज़ का ब्लड ग्रुप क्या है? जैसे: B+ या O-\nपता नहीं हो तो 0 भेजें।",
        "d_group": "आपका ब्लड ग्रुप क्या है? जैसे: B+ या O-\nपता नहीं हो तो 0 भेजें।",
        "p_condition": "मरीज़ की मुख्य बीमारी क्या है?\n1. थैलेसीमिया\n2. सिकल सेल रोग\n3. कैंसर या कीमोथेरेपी\nया लिखकर भेजें।",
        "p_other": "कोई और स्वास्थ्य समस्या या एलर्जी?\n1. कोई नहीं\nया लिखकर भेजें।",
        "d_conditions": "क्या आपको कोई लंबी बीमारी है, जैसे दिल की बीमारी, इंसुलिन वाली डायबिटीज़, मिर्गी या कैंसर?\n1. नहीं\nया लिखें कौन सी।",
        "d_infections": "क्या आप कभी HIV, हेपेटाइटिस B या C, या सिफलिस में पॉज़िटिव पाए गए हैं?\n1. नहीं\n2. हाँ",
        "d_recent": "पिछले 6 महीनों में क्या आपकी सर्जरी हुई, टैटू या पियर्सिंग करवाई, या मलेरिया, पीलिया या कोई गंभीर बीमारी हुई?\n1. नहीं\nया लिखें क्या।",
        "d_meds": "क्या आप रोज़ कोई दवा लेते हैं?\n1. नहीं\nया लिखें कौन सी।",
        "thanks_donated": "रक्तदान के लिए धन्यवाद। आप शायद {date} के बाद फिर रक्तदान कर सकते हैं।",
        "ask_explain": "अपनी रिपोर्ट की फ़ोटो भेजें या अपना सवाल लिखें।",
        "explain_more": "यह चिकित्सीय सलाह नहीं है। कृपया अपने डॉक्टर से पूछें।\n\nदूसरी रिपोर्ट या सवाल भेजें, या *menu* लिखें।",
        "reminders_list": "*आपके रिमाइंडर*\n{items}",
        "reminders_none": "अभी आपका कोई रिमाइंडर नहीं है।",
        "reminders_menu": "आप क्या करना चाहेंगे?\n1. रिमाइंडर जोड़ें\n2. सभी रिमाइंडर हटाएँ\n3. मेनू पर वापस",
        "r_what": "मैं आपको किस बात की याद दिलाऊँ? जैसे: फोलविट की गोली, या थैलेसीमिया OPD जाना।",
        "r_repeat": "कितनी बार?\n1. हर दिन\n2. एक बार, किसी तारीख को\n3. हर कुछ हफ़्तों में",
        "r_weeks": "हर कितने हफ़्ते में? एक संख्या भेजें, जैसे 3।",
        "r_date": "किस तारीख को? जैसे: कल, या 25/12/2026",
        "r_time": "किस समय? जैसे: सुबह 8 बजे, या 17:30",
        "r_saved_daily": "हो गया। मैं आपको हर दिन {time} पर *{what}* की याद दिलाऊँगा।",
        "r_saved_once": "हो गया। मैं आपको {date} को {time} पर *{what}* की याद दिलाऊँगा, और एक शाम पहले भी।",
        "r_saved_weeks": "हो गया। मैं आपको {date} से हर {weeks} हफ़्ते में {time} पर *{what}* की याद दिलाऊँगा, और हर बार एक शाम पहले भी।",
        "r_cleared": "आपके सभी रिमाइंडर हटा दिए गए हैं।",
        "r_due_daily": "याद दिलाना: *{what}* ({time})।\nसिर्फ़ डॉक्टर की सलाह के अनुसार लें।",
        "r_due_today": "याद दिलाना: आज {time} पर *{what}*।",
        "r_due_tomorrow": "याद दिलाना: कल {time} पर *{what}*।",
        "r_offer": "रिपोर्ट में {date} को *{what}* लिखा है। क्या मैं एक शाम पहले और उसी दिन याद दिलाऊँ?\n1. हाँ\n2. नहीं",
        "r_off": "ठीक है, कोई रिमाइंडर नहीं।",
        "r_item_daily": "- {what}: हर दिन {time}",
        "r_item_once": "- {what}: {date}, {time}",
        "r_item_weeks": "- {what}: हर {weeks} हफ़्ते, अगली बार {date}, {time}",
    },
    "te": {
        "consent": "మీ వివరాలు మరియు లొకేషన్‌ను రక్తం మరియు సహాయం ఏర్పాటు చేయడానికి మాత్రమే ఉపయోగిస్తాము. ఇది సరేనా?\n1. అవును\n2. కాదు",
        "consent_no": "పర్వాలేదు. మీ వివరాలు ఉంచలేదు. మళ్ళీ ప్రారంభించడానికి ఎప్పుడైనా సందేశం పంపండి.",
        "menu": "మీరు ఎవరు?\n1. నేను రోగిని\n2. నేను రక్తదాతను\n\nఇక్కడికి తిరిగి రావడానికి *menu*, వ్యక్తితో మాట్లాడటానికి *help* అని పంపండి.",
        "ask_location": "మీరు ఎక్కడ ఉన్నారు? 📎 నొక్కి, *Location* ఎంచుకుని, మీ ప్రస్తుత లొకేషన్ పంపండి.\nలేదా మీ నగరం లేదా పిన్‌కోడ్ టైప్ చేయండి.",
        "location_unknown": "ఆ ప్రదేశం కనిపించలేదు. దయచేసి మీ లొకేషన్ పంపండి లేదా దగ్గరి పెద్ద నగరం టైప్ చేయండి.",
        "no_location": "సరే, లొకేషన్ లేకుండా కొనసాగుదాం.",
        "nearest": "మా నెట్‌వర్క్‌లో దగ్గరి ఆసుపత్రి:\n*{name}*, {city}{distance}",
        "nearest_far": "ఇది మీకు దూరంగా ఉంది. వాలంటీర్‌తో మాట్లాడటానికి *help* అని పంపండి.",
        "patient_menu": "మేము ఎలా సహాయం చేయాలి?\n1. నాకు రక్తం కావాలి\n2. నా రిపోర్ట్ వివరించండి\n3. నా రిమైండర్లు",
        "use_nearest": "లేదా {name} కోసం 1 పంపండి.",
        "donor_menu": "మేము ఎలా సహాయం చేయాలి?\n1. రక్తదానానికి పేరు నమోదు చేయండి\n2. ప్రశ్న అడగండి",
        "ask_doubt": "రక్తదానం గురించి మీ ప్రశ్న ఏమిటి? టైప్ చేయండి లేదా మాట్లాడి పంపండి.",
        "doubt_more": "ఎవరు రక్తదానం చేయవచ్చో తుది తనిఖీ బ్లడ్ బ్యాంక్ చేస్తుంది.\n\nమరో ప్రశ్న అడగండి లేదా *menu* అని పంపండి.",
        "donor_home": "మళ్ళీ స్వాగతం, {name}.\n1. నా వివరాలు మార్చండి\n2. ప్రశ్న అడగండి\n3. {toggle}",
        "turn_off": "సందేశాలు ఆపండి",
        "turn_on": "సందేశాలు ప్రారంభించండి",
        "alerts_paused": "సందేశాలు ఆపబడ్డాయి. మెను నుండి మళ్ళీ ప్రారంభించవచ్చు.",
        "still_waiting": "మీ అభ్యర్థన {ref}ను ఇంకా నిర్ధారిస్తున్నాము.",
        "helpline": "మీరు బ్లడ్ వారియర్స్‌కు {phone}లో కూడా కాల్ చేయవచ్చు.",
        "status_none": "మీకు తెరిచి ఉన్న అభ్యర్థనలు లేవు.",
        "status_pending": "{ref}: వాలంటీర్ నిర్ధారణ కోసం వేచి ఉంది.",
        "status_open": "{req_id}: నిర్ధారించబడింది. ఇప్పటివరకు {units}లో {accepted} దాతలు దొరికారు.",
        "filled": "{req_id} కోసం సరిపడా దాతలు స్పందించారు. తదుపరి ఏర్పాట్లు ఒక వాలంటీర్ చేస్తారు.",
        "closed": "అభ్యర్థన {req_id} ముగిసింది. దాతలను సంప్రదించడం ఆపేస్తాము.",
        "duplicate": "ఈ అభ్యర్థన ఇప్పటికే *{ref}*గా ఉంది. చూడటానికి *status* అని పంపండి.",
        "ask_delete": "ఈ బాట్ నుండి మీ వివరాలు తొలగించాలా? మీ అభ్యర్థనలు రద్దు అవుతాయి.\n1. అవును, తొలగించండి\n2. వద్దు",
        "deleted": "మీ వివరాలు తొలగించబడ్డాయి. సేవ్ చేసిన అభ్యర్థనలను వాలంటీర్ తొలగిస్తారు.",
        "too_many": "మీరు చాలా సందేశాలు పంపారు. దయచేసి కొంత సేపు ఆగండి, అత్యవసరమైతే 108కి కాల్ చేయండి.",
        "not_understood": "క్షమించండి, నాకు అర్థం కాలేదు. దయచేసి మళ్ళీ ప్రయత్నించండి.",
        "handover": "ఒక వాలంటీర్ త్వరలో మిమ్మల్ని సంప్రదిస్తారు.",
        "reading": "ఇప్పుడు చదువుతున్నాము. దీనికి ఒక నిమిషం పట్టవచ్చు.",
        "unreadable": "నేను దీన్ని చదవలేకపోయాను. దయచేసి స్పష్టమైన ఫోటో పంపండి లేదా వివరాలు టైప్ చేయండి.",
        "error": "క్షమించండి, ఏదో తప్పు జరిగింది. దయచేసి మళ్ళీ ప్రయత్నించండి లేదా *help* అని పంపండి.",
        "stop": "ఇకపై రక్తదాన సందేశాలు రావు. మీ సహకారానికి ధన్యవాదాలు.",
        "emergency": "రోగి ప్రాణానికి ప్రమాదం ఉంటే వెంటనే 108కి కాల్ చేయండి లేదా దగ్గరి ఆసుపత్రికి వెళ్ళండి.",
        "ask_request": "డాక్టర్ చీటీ ఫోటో పంపండి, లేదా వివరాలు టైప్ చేయండి లేదా మాట్లాడి పంపండి.",
        "understood": "నాకు అర్థమైనది:\n{summary}\n\nఇది సరైనదేనా?\n1. అవును\n2. మార్చాలి",
        "ask_change": "ఏమి మార్చాలి? ఉదాహరణకు: 3 యూనిట్లు, లేదా అపోలో ఆసుపత్రి.",
        "use_saved": "మీ సేవ్ చేసిన వివరాలు వాడాలా?\n{summary}\n\n1. అవును\n2. కాదు",
        "use_account": "మీ బ్లడ్ వారియర్స్ ఖాతా దొరికింది:\n- పేరు: {name}\n- బ్లడ్ గ్రూప్: {group}\n\nఈ వివరాలు వాడాలా?\n1. అవును\n2. కాదు",
        "nothing_found": "ఇందులో రక్త అభ్యర్థన వివరాలు కనిపించలేదు.",
        "blood_group_required": "ఏ బ్లడ్ గ్రూప్ కావాలి? ఉదాహరణకు: B+ లేదా O-",
        "conflict": "ఒకటి కంటే ఎక్కువ బ్లడ్ గ్రూపులు కనిపించాయి ({options}). ఏది సరైనది?",
        "units_required": "ఎన్ని యూనిట్లు కావాలి? సంఖ్య పంపండి.",
        "hospital_name": "రోగి ఏ ఆసుపత్రిలో ఉన్నారు?",
        "city_district": "ఆసుపత్రి ఏ నగరం లేదా జిల్లాలో ఉంది?",
        "attendant_contact": "ఏ మొబైల్ నంబర్‌కు కాల్ చేయాలి?\n1. ఇదే వాట్సాప్ నంబర్\nలేదా 10 అంకెల నంబర్ పంపండి.",
        "required_by_date": "రక్తం ఎప్పటిలోగా కావాలి? ఉదాహరణకు: ఈరోజు, రేపు లేదా 25/12/2026",
        "submitted": "ధన్యవాదాలు. మీ రిఫరెన్స్ *{ref}*. నిర్ధారించడానికి ఒక వాలంటీర్ మీకు కాల్ చేస్తారు.",
        "approved": "మీ అభ్యర్థన *{req_id}*గా నిర్ధారించబడింది. దాతలను సంప్రదిస్తున్నాము. మీరు ఈ సందేశాన్ని పంచుకోవచ్చు:",
        "rejected": "అభ్యర్థన {ref}ను నిర్ధారించలేకపోయాము. ఒక వాలంటీర్ మిమ్మల్ని సంప్రదిస్తారు.",
        "donor_found": "{req_id} కోసం ఒక దాత స్పందించారు. ఒక వాలంటీర్ మిమ్మల్ని కలుపుతారు.",
        "donor_name": "రక్తదానానికి ముందుకు వచ్చినందుకు ధన్యవాదాలు. మీ పేరు ఏమిటి?",
        "donor_group": "మీ బ్లడ్ గ్రూప్ ఏమిటి? ఉదాహరణకు: B+ లేదా O-\nతెలియకపోతే *help* అని పంపండి.",
        "donor_gender": "మీరు:\n1. పురుషుడు\n2. స్త్రీ",
        "donor_last": "మీరు చివరిగా ఎప్పుడు రక్తదానం చేశారు? తేదీ పంపండి, ఉదా. 25/06/2026.\nఎప్పుడూ చేయకపోతే 2 పంపండి.",
        "donor_check": "ఇవన్నీ మీకు వర్తిస్తాయా?\n- వయస్సు 18 నుండి 65\n- బరువు కనీసం 45 కిలోలు\n- ఈరోజు ఆరోగ్యంగా ఉన్నారు\n\n1. అవును\n2. కాదు లేదా ఖచ్చితంగా తెలియదు",
        "donor_maybe": "మీరు రక్తదానం చేయగలరు అనిపిస్తోంది. తుది తనిఖీ బ్లడ్ బ్యాంక్ చేస్తుంది.",
        "donor_wait": "మీరు {date} తర్వాత మళ్ళీ రక్తదానం చేయగలరు అనిపిస్తోంది. తుది తనిఖీ బ్లడ్ బ్యాంక్ చేస్తుంది.",
        "donor_not_now": "ధన్యవాదాలు. మీరు ఇప్పుడు రక్తదానం చేయలేకపోవచ్చు. బ్లడ్ బ్యాంక్ లేదా వాలంటీర్ సలహా ఇవ్వగలరు.",
        "donor_alerts": "మీ దగ్గర ఎవరికైనా మీ బ్లడ్ గ్రూప్ అవసరమైనప్పుడు సందేశం పంపవచ్చా?\n1. అవును\n2. ఇప్పుడు వద్దు",
        "alerts_on": "ధన్యవాదాలు. అవసరమైనప్పుడు సందేశం పంపుతాము. ఆపడానికి *stop* అని పంపండి.",
        "alerts_off": "సరే, సందేశాలు పంపము. ధన్యవాదాలు.",
        "alert": "🩸 {group} కావాలి, {units} యూనిట్లు, {hospital}, {city}, {date} లోపు. మీరు సహాయం చేయగలరా?\n1. అవును\n2. ఈరోజు కాదు",
        "alert_yes": "ధన్యవాదాలు! సమయం మరియు స్థలం చెప్పడానికి ఒక వాలంటీర్ కాల్ చేస్తారు.",
        "alert_no": "స్పందించినందుకు ధన్యవాదాలు.",
        "alert_closed": "ధన్యవాదాలు, కానీ ఈ అభ్యర్థన ముగిసింది లేదా మీరు ఇప్పటికే స్పందించారు.",
        "welcome_back": "మళ్ళీ స్వాగతం, {name}.",
        "profile_intro_patient": "ముందుగా రోగి గురించి కొన్ని వివరాలు. ఇది ఒక నిమిషం పడుతుంది.",
        "profile_intro_donor": "ముందుగా మీ గురించి కొన్ని వివరాలు. ఇది ఒక నిమిషం పడుతుంది.",
        "profile_saved": "ధన్యవాదాలు, మీ వివరాలు సేవ్ అయ్యాయి.",
        "p_name": "రోగి పూర్తి పేరు ఏమిటి?",
        "d_name": "మీ పూర్తి పేరు ఏమిటి?",
        "p_age": "రోగి వయస్సు ఎంత? ఒక సంఖ్య పంపండి.",
        "d_age": "మీ వయస్సు ఎంత? ఒక సంఖ్య పంపండి.",
        "p_gender": "రోగి:\n1. పురుషుడు\n2. స్త్రీ\n3. ఇతరులు",
        "d_gender": "మీరు:\n1. పురుషుడు\n2. స్త్రీ\n3. ఇతరులు",
        "p_group": "రోగి బ్లడ్ గ్రూప్ ఏమిటి? ఉదాహరణ: B+ లేదా O-\nతెలియకపోతే 0 పంపండి.",
        "d_group": "మీ బ్లడ్ గ్రూప్ ఏమిటి? ఉదాహరణ: B+ లేదా O-\nతెలియకపోతే 0 పంపండి.",
        "p_condition": "రోగి ప్రధాన ఆరోగ్య సమస్య ఏమిటి?\n1. థలసేమియా\n2. సికిల్ సెల్ వ్యాధి\n3. క్యాన్సర్ లేదా కీమోథెరపీ\nలేదా టైప్ చేయండి.",
        "p_other": "ఇంకేమైనా ఆరోగ్య సమస్యలు లేదా అలర్జీలు ఉన్నాయా?\n1. ఏమీ లేవు\nలేదా టైప్ చేయండి.",
        "d_conditions": "మీకు గుండె జబ్బు, ఇన్సులిన్ వాడే మధుమేహం, మూర్ఛ లేదా క్యాన్సర్ వంటి దీర్ఘకాలిక వ్యాధి ఉందా?\n1. లేదు\nలేదా ఏదో టైప్ చేయండి.",
        "d_infections": "మీకు ఎప్పుడైనా HIV, హెపటైటిస్ B లేదా C, లేదా సిఫిలిస్ పాజిటివ్ వచ్చిందా?\n1. లేదు\n2. అవును",
        "d_recent": "గత 6 నెలల్లో మీకు శస్త్రచికిత్స, టాటూ లేదా పియర్సింగ్, మలేరియా, కామెర్లు లేదా తీవ్రమైన అనారోగ్యం జరిగిందా?\n1. లేదు\nలేదా ఏమిటో టైప్ చేయండి.",
        "d_meds": "మీరు రోజూ ఏమైనా మందులు వాడుతున్నారా?\n1. లేదు\nలేదా ఏవో టైప్ చేయండి.",
        "thanks_donated": "రక్తదానం చేసినందుకు ధన్యవాదాలు. మీరు {date} తర్వాత మళ్ళీ చేయగలరు అనిపిస్తోంది.",
        "ask_explain": "మీ రిపోర్ట్ ఫోటో పంపండి లేదా మీ ప్రశ్న టైప్ చేయండి.",
        "explain_more": "ఇది వైద్య సలహా కాదు. దయచేసి మీ డాక్టర్‌ను అడగండి.\n\nమరో రిపోర్ట్ లేదా ప్రశ్న పంపండి, లేదా *menu* అని పంపండి.",
        "reminders_list": "*మీ రిమైండర్లు*\n{items}",
        "reminders_none": "మీకు ఇంకా రిమైండర్లు లేవు.",
        "reminders_menu": "మీరు ఏమి చేయాలనుకుంటున్నారు?\n1. రిమైండర్ జోడించండి\n2. అన్ని రిమైండర్లు తొలగించండి\n3. మెనూకి తిరిగి",
        "r_what": "దేని గురించి గుర్తు చేయాలి? ఉదా: ఫోలివిట్ మాత్ర, లేదా తలసేమియా OPD సందర్శన.",
        "r_repeat": "ఎంత తరచుగా?\n1. ప్రతి రోజు\n2. ఒకసారి, ఒక తేదీన\n3. కొన్ని వారాలకు ఒకసారి",
        "r_weeks": "ఎన్ని వారాలకు ఒకసారి? ఒక సంఖ్య పంపండి, ఉదా: 3.",
        "r_date": "ఏ తేదీన? ఉదా: రేపు, లేదా 25/12/2026",
        "r_time": "ఏ సమయానికి? ఉదా: ఉదయం 8, లేదా 17:30",
        "r_saved_daily": "అయింది. ప్రతి రోజు {time}కి *{what}* గురించి గుర్తు చేస్తాను.",
        "r_saved_once": "అయింది. {date}న {time}కి *{what}* గురించి గుర్తు చేస్తాను, ముందు రోజు సాయంత్రం కూడా.",
        "r_saved_weeks": "అయింది. {date} నుండి ప్రతి {weeks} వారాలకు {time}కి *{what}* గురించి గుర్తు చేస్తాను, ప్రతిసారి ముందు రోజు సాయంత్రం కూడా.",
        "r_cleared": "మీ అన్ని రిమైండర్లు తొలగించబడ్డాయి.",
        "r_due_daily": "గుర్తు: *{what}* ({time}).\nడాక్టర్ సూచించినట్లు మాత్రమే తీసుకోండి.",
        "r_due_today": "గుర్తు: ఈ రోజు {time}కి *{what}*.",
        "r_due_tomorrow": "గుర్తు: రేపు {time}కి *{what}*.",
        "r_offer": "రిపోర్ట్‌లో {date}న *{what}* ఉంది. ముందు రోజు సాయంత్రం, ఆ రోజున గుర్తు చేయాలా?\n1. అవును\n2. వద్దు",
        "r_off": "సరే, రిమైండర్ లేదు.",
        "r_item_daily": "- {what}: ప్రతి రోజు {time}",
        "r_item_once": "- {what}: {date}, {time}",
        "r_item_weeks": "- {what}: ప్రతి {weeks} వారాలకు, తదుపరి {date}, {time}",
    },
}

LANGUAGE_MENU = (
    "🙏 Welcome to Blood Warriors. Choose your language:\n"
    "🙏 ब्लड वॉरियर्स में स्वागत है। अपनी भाषा चुनें:\n"
    "🙏 బ్లడ్ వారియర్స్‌కు స్వాగతం. మీ భాష ఎంచుకోండి:\n\n"
    "1. English\n2. हिंदी\n3. తెలుగు"
)

SUMMARY_LABELS = {
    "en": {"blood_group_required": "Blood group", "units_required": "Units", "hospital_name": "Hospital",
           "city_district": "City", "attendant_contact": "Contact", "required_by_date": "Needed by"},
    "hi": {"blood_group_required": "ब्लड ग्रुप", "units_required": "यूनिट", "hospital_name": "अस्पताल",
           "city_district": "शहर", "attendant_contact": "संपर्क", "required_by_date": "कब तक"},
    "te": {"blood_group_required": "బ్లడ్ గ్రూప్", "units_required": "యూనిట్లు", "hospital_name": "ఆసుపత్రి",
           "city_district": "నగరం", "attendant_contact": "సంప్రదింపు", "required_by_date": "ఎప్పటిలోగా"},
}

YES_WORDS = {"1", "one", "yes", "y", "ok", "okay", "haan", "ha", "han", "हाँ", "हां", "ठीक", "avunu", "అవును", "సరే"}
NO_WORDS = {"2", "two", "no", "n", "nahi", "nahin", "नहीं", "kadu", "ledu", "కాదు", "లేదు", "వద్దు"}
MENU_WORDS = {"menu", "मेनू", "मेन्यू", "మెను"}
HELP_WORDS = {"help", "मदद", "सहायता", "సహాయం"}
STOP_WORDS = {"stop", "रोको", "बंद", "ఆపు"}
LANGUAGE_WORDS = {"language", "भाषा", "భాష"}
STATUS_WORDS = {"status", "स्थिति", "స్థితి"}
DONE_WORDS = {"done", "arranged", "मिल गया", "हो गया", "దొరికింది", "అయింది"}
DELETE_WORDS = {"delete", "हटाएँ", "తొలగించు"}
REMINDER_WORDS = {"reminders", "reminder", "रिमाइंडर", "రిమైండర్", "రిమైండర్లు"}
GREETINGS = {"hi", "hello", "hey", "namaste", "namaskar", "नमस्ते", "నమస్కారం"}

DATE_WORDS = {"आज": "today", "अभी": "today", "कल": "tomorrow", "ఈరోజు": "today", "వెంటనే": "today",
              "ఇప్పుడే": "today", "రేపు": "tomorrow", "aaj": "today", "kal": "tomorrow",
              "ivvala": "today", "repu": "tomorrow"}

BLOOD_GROUP_PATTERN = re.compile(
    r"(?<![A-Za-z0-9])(?:AB|A|B|O)\s*(?:\+\s*ve|-\s*ve|\+|-|positive|pos|negative|neg)(?![A-Za-z])",
    re.IGNORECASE,
)
REQUEST_WORDS = re.compile(
    r"\b(blood|units?|khoon|raktham|raktam)\b|खून|रक्त|రక్తం|రక్త", re.IGNORECASE
)
DONATE_WORDS = re.compile(r"donat|दान|दाता|దానం|దాత", re.IGNORECASE)
PATIENT_WORDS = re.compile(r"patient|मरीज़|मरीज|రోగి", re.IGNORECASE)
SOS_WORD = re.compile(r"\bsos\b", re.IGNORECASE)


# ---------------------------------------------------------------------------
# Small helpers (no side effects)
# ---------------------------------------------------------------------------

def detect_language(text: str) -> Optional[str]:
    if re.search(r"[ऀ-ॿ]", text):
        return "hi"
    if re.search(r"[ఀ-౿]", text):
        return "te"
    return None


def word(text: str) -> str:
    return text.strip().strip(".!?,।").casefold()


def is_yes(text: str) -> bool:
    return word(text) in YES_WORDS


def is_no(text: str) -> bool:
    return word(text) in NO_WORDS


def blood_groups_in(text: str) -> list[str]:
    found = []
    for match in BLOOD_GROUP_PATTERN.findall(text or ""):
        group = bs.normalize_blood_group(match)
        if group and group not in found:
            found.append(group)
    return found


def looks_like_request(text: str) -> bool:
    if not text or DONATE_WORDS.search(text):
        return False
    return bool(blood_groups_in(text) or REQUEST_WORDS.search(text))


def parse_needed_by(text: str) -> Optional[str]:
    """A date that is today or later; a past date is not a deadline."""
    lowered = word(text)
    value = bs.normalize_date(DATE_WORDS.get(lowered, text))
    return value if value and value >= date.today().isoformat() else None


# A time of day, typed or said: "8 am", "8:30 pm", "17:30", "सुबह 8", "రాత్రి 9".
PM_WORDS = ("शाम", "रात", "दोपहर", "sham", "raat", "సాయంత్రం", "రాత్రి", "మధ్యాహ్నం")
AM_WORDS = ("सुबह", "subah", "ఉదయం", "udayam")


def parse_time(text: str) -> Optional[str]:
    said = text.casefold()
    match = re.search(r"(\d{1,2})(?:\s*[:.]\s*(\d{2}))?", said)
    if not match:
        return None
    hour, minute = int(match.group(1)), int(match.group(2) or 0)
    latin = set(re.findall(r"[a-z]+", said.replace(".", "")))
    pm = bool(latin & {"pm", "evening", "night"}) or any(w in said for w in PM_WORDS)
    am = bool(latin & {"am", "morning"}) or any(w in said for w in AM_WORDS)
    if pm and hour < 12:
        hour += 12
    elif am and hour == 12:
        hour = 0
    return f"{hour:02d}:{minute:02d}" if hour < 24 and minute < 60 else None


def show_time(hhmm: str, lang: str) -> str:
    """08:00 -> "8:00 am" in English; Hindi and Telugu use the 24-hour clock."""
    hour, minute = map(int, hhmm.split(":"))
    if lang != "en":
        return hhmm
    return f"{(hour % 12) or 12}:{minute:02d} {'am' if hour < 12 else 'pm'}"


# Reminder messages go out at these points around a dated reminder.
EVENING_BEFORE = "18:00"
REMINDER_LATE_SECONDS = 6 * 3600  # after the bot was off longer than this, skip the stale reminder


# Number words people say in a voice note or type out: English, Hindi (both scripts) and Telugu.
NUMBER_WORDS = {
    1: ("one", "ek", "एक", "okati", "ఒకటి", "ఒక"),
    2: ("two", "do", "दो", "rendu", "రెండు"),
    3: ("three", "teen", "तीन", "moodu", "mudu", "మూడు"),
    4: ("four", "char", "chaar", "चार", "nalugu", "నాలుగు"),
    5: ("five", "paanch", "panch", "पांच", "पाँच", "aidu", "ఐదు"),
    6: ("six", "chhe", "chhah", "छह", "छः", "aaru", "ఆరు"),
    7: ("seven", "saat", "सात", "edu", "ఏడు"),
    8: ("eight", "aath", "आठ", "enimidi", "ఎనిమిది"),
    9: ("nine", "nau", "नौ", "tommidi", "తొమ్మిది"),
    10: ("ten", "das", "दस", "padi", "పది"),
}


def parse_units(text: str) -> Optional[int]:
    match = re.search(r"\d+", text)
    units = int(match.group()) if match else None
    if units is None and len(text.split()) <= 6:
        # "two units", "do unit", "రెండు యూనిట్లు": only in a short answer, so a sentence like
        # "what do I do" is not read as 2.
        # Split on spaces, not \w: Hindi and Telugu vowel signs are not \w characters.
        words = {w.strip(".,!?।:;\"'") for w in text.casefold().split()}
        units = next((n for n, names in NUMBER_WORDS.items() if words & set(names)), None)
    return units if units and 1 <= units <= MAX_UNITS else None


# A blood group said aloud: "b plus", "बी पॉजिटिव", "బి పాజిటివ్".
SPOKEN_GROUP_PARTS = (
    # (?<!\S) / (?!\S) instead of \b: Hindi and Telugu vowel signs are not \w characters.
    (r"एबी|ఏబీ|ఎబి", "AB"), (r"(?<!\S)(?:बी|బి|బీ)(?!\S)", "B"),
    (r"(?<!\S)(?:ए|ఏ|ఎ)(?!\S)", "A"), (r"(?<!\S)(?:ओ|ఓ|ఒ)(?!\S)", "O"),
    (r"plus|पॉजिटिव|पॉज़िटिव|पाजिटिव|पॉजिटिव्ह|పాజిటివ్|పాసిటివ్", "+"),
    (r"minus|नेगेटिव|नेगटिव|నెగటివ్|నెగెటివ్", "-"),
)


def spoken_blood_group(text: str) -> Optional[str]:
    said = text.casefold()
    for pattern, symbol in SPOKEN_GROUP_PARTS:
        said = re.sub(pattern, f" {symbol} ", said)
    return bs.normalize_blood_group(re.sub(r"\s+", "", said)) or bs.normalize_blood_group(said)


def valid_mobile(value) -> Optional[str]:
    phone = bs.normalize_phone(value)
    return phone if phone and re.fullmatch(r"[6-9]\d{9}", phone) else None


# Basic details asked once per phone number and role, then kept (see Bot._choose_role).
# Each field maps to its question's TEXT key.
PROFILE_QUESTIONS = {
    "patient": {"name": "p_name", "age": "p_age", "gender": "p_gender", "blood_group": "p_group",
                "diagnosis": "p_condition", "other_conditions": "p_other"},
    "donor": {"name": "d_name", "age": "d_age", "gender": "d_gender", "blood_group": "d_group",
              "conditions": "d_conditions", "infections": "d_infections", "recent_events": "d_recent",
              "medications": "d_meds"},
}
GENDER_WORDS = {
    "male": {"1", "male", "m", "man", "boy", "पुरुष", "purush", "ladka", "పురుషుడు", "magavadu"},
    "female": {"2", "female", "f", "woman", "girl", "महिला", "स्त्री", "mahila", "ladki", "స్త్రీ", "aadadi"},
    "other": {"3", "other", "others", "अन्य", "ఇతరులు"},
}
UNKNOWN_WORDS = {"0", "unknown", "dont know", "don't know", "do not know", "not sure", "pata nahi",
                 "पता नहीं", "नहीं पता", "తెలియదు"}
DIAGNOSES = {"1": "Thalassemia", "2": "Sickle cell disease", "3": "Cancer or chemotherapy"}


def parse_profile_answer(name: str, text: str):
    """The value for one profile question, or None if the answer does not fit."""
    answer = word(text)
    if name == "name":
        typed = text.strip()
        return typed[:80] if len(typed) >= 2 and not typed.isdigit() else None
    if name == "age":
        found = re.search(r"\d{1,3}", text)
        return int(found.group()) if found and 0 < int(found.group()) <= 120 else None
    if name == "gender":
        return next((gender for gender, words in GENDER_WORDS.items() if answer in words), None)
    if name == "blood_group":
        return "Unknown" if answer in UNKNOWN_WORDS else bs.normalize_blood_group(text)
    if name == "diagnosis":
        return DIAGNOSES.get(answer) or (text.strip()[:200] if len(text.strip()) >= 2 else None)
    if name == "infections":  # "1. No  2. Yes": check the numbers first, since "1" also means yes elsewhere
        if answer == "1":
            return "No"
        if answer == "2":
            return "Yes"
        return "Yes" if is_yes(text) else "No" if is_no(text) else None
    # Free-text medical questions: "1. None / No, or type it"
    if answer == "1" or is_no(text):
        return "None"
    return text.strip()[:200] if len(text.strip()) >= 2 else None


def next_donation_date(donor: dict) -> Optional[str]:
    if not donor.get("last_donation"):
        return None
    gap = DONATION_GAP_DAYS.get(donor.get("gender"), DONATION_GAP_DAYS["female"])
    return (date.fromisoformat(donor["last_donation"]) + timedelta(days=gap)).isoformat()


def can_donate_today(donor: dict) -> bool:
    due = next_donation_date(donor)
    return due is None or due <= date.today().isoformat()


def distance_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Straight-line distance between two points on Earth."""
    to_rad = math.pi / 180
    a = (math.sin((lat2 - lat1) * to_rad / 2) ** 2
         + math.cos(lat1 * to_rad) * math.cos(lat2 * to_rad) * math.sin((lng2 - lng1) * to_rad / 2) ** 2)
    return 6371 * 2 * math.asin(math.sqrt(a))


def load_hospitals(path: Path = HOSPITALS_CSV) -> list[dict]:
    """The hospitals the bot may recommend, from an editable CSV."""
    if not Path(path).is_file():
        logger.warning("Hospital list %s not found: the bot cannot suggest a nearest hospital", path)
        return []
    with open(path, encoding="utf-8-sig", newline="") as f:
        return [
            {
                "name": row["Hospital_Name"].strip(),
                "city": row["City_District"].strip(),
                "pincode": row["Pincode"].strip(),
                "lat": float(row["Latitude"]),
                "lng": float(row["Longitude"]),
                "exact": row["Location_Precision"].strip() == "hospital",
            }
            for row in csv.DictReader(f)
        ]


def nearest_hospital(hospitals: list[dict], lat: float, lng: float) -> Optional[tuple[dict, float]]:
    if not hospitals:
        return None
    best = min(hospitals, key=lambda h: distance_km(lat, lng, h["lat"], h["lng"]))
    return best, distance_km(lat, lng, best["lat"], best["lng"])


def place_from_text(hospitals: list[dict], text: str) -> Optional[dict]:
    """Turn a typed city or pincode into a point, using the hospitals we know there."""
    typed = text.strip().casefold()
    pincode = re.search(r"\b\d{6}\b", typed)
    if pincode:
        matches = [h for h in hospitals if h["pincode"][:3] == pincode.group()[:3]]
    else:
        matches = [h for h in hospitals if len(typed) >= 3 and (h["city"].casefold() in typed or typed in h["city"].casefold())]
    if not matches:
        return None
    return {
        "lat": sum(h["lat"] for h in matches) / len(matches),
        "lng": sum(h["lng"] for h in matches) / len(matches),
    }


def split_message(text: str, limit: int = MAX_MESSAGE_CHARS) -> list[str]:
    parts, current = [], ""
    for line in text.split("\n"):
        while len(line) > limit:
            if current:
                parts.append(current)
                current = ""
            parts.append(line[:limit])
            line = line[limit:]
        candidate = f"{current}\n{line}" if current else line
        if len(candidate) > limit:
            parts.append(current)
            current = line
        else:
            current = candidate
    if current.strip():
        parts.append(current)
    return parts


def valid_twilio_signature(auth_token: str, url: str, params: dict, signature: str) -> bool:
    """Twilio signs the webhook URL plus the sorted form fields with the account's auth token."""
    payload = url + "".join(f"{key}{params[key]}" for key in sorted(params))
    digest = hmac.new(auth_token.encode(), payload.encode(), hashlib.sha1).digest()
    expected = base64.b64encode(digest).decode()
    return hmac.compare_digest(expected, signature or "")


# ---------------------------------------------------------------------------
# Talking to Twilio
# ---------------------------------------------------------------------------

def twilio_send(sender_id: str, to: str, body: str) -> None:
    sid, token = os.environ["TWILIO_ACCOUNT_SID"], os.environ["TWILIO_AUTH_TOKEN"]
    for part in split_message(body):
        response = requests.post(
            f"{TWILIO_API}/{sid}/Messages.json",
            auth=(sid, token),
            data={"From": sender_id, "To": to, "Body": part},
            timeout=20,
        )
        if not response.ok:
            try:
                error = response.json()
            except ValueError:
                error = {}
            logger.warning("Twilio send failed with status %s: error %s, %s", response.status_code,
                           error.get("code"), error.get("message"))


def twilio_fetch_media(url: str) -> bytes:
    if not url.startswith(TWILIO_API):
        raise ValueError("Media is not hosted by Twilio")
    response = requests.get(
        url, auth=(os.environ["TWILIO_ACCOUNT_SID"], os.environ["TWILIO_AUTH_TOKEN"]), timeout=30
    )
    response.raise_for_status()
    if len(response.content) > MAX_MEDIA_BYTES:
        raise ValueError("Media is too large")
    return response.content


# ---------------------------------------------------------------------------
# Talking to Meta (WhatsApp Cloud API): free test number, no Twilio account needed
# ---------------------------------------------------------------------------

META_MEDIA_PREFIX = "meta:"


def meta_api() -> str:
    return f"https://graph.facebook.com/{os.getenv('META_GRAPH_VERSION', 'v23.0')}"


def valid_meta_signature(app_secret: str, body: bytes, signature: str) -> bool:
    """Meta signs the raw request body with the app secret (X-Hub-Signature-256)."""
    expected = "sha256=" + hmac.new(app_secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature or "")


def meta_messages(payload: dict) -> list[dict]:
    """The incoming messages in a webhook call, as handle_message arguments.
    Delivery and read receipts come through the same webhook and are skipped."""
    found = []
    for entry in payload.get("entry") or []:
        for change in entry.get("changes") or []:
            for status in (change.get("value") or {}).get("statuses") or []:
                if status.get("status") == "failed":
                    for error in status.get("errors") or [{}]:
                        logger.warning("Meta could not deliver a message: error %s, %s", error.get("code"),
                                       (error.get("error_data") or {}).get("details") or error.get("title"))
            for message in (change.get("value") or {}).get("messages") or []:
                kind = message.get("type")
                item = {"sender": f"whatsapp:+{message.get('from', '')}", "text": "", "media_url": "",
                        "media_type": "", "latitude": "", "longitude": "", "message_id": message.get("id", "")}
                if kind == "text":
                    item["text"] = (message.get("text") or {}).get("body", "")
                elif kind in ("image", "document", "audio"):
                    media = message.get(kind) or {}
                    item["text"] = media.get("caption", "")
                    item["media_url"] = META_MEDIA_PREFIX + media.get("id", "")
                    item["media_type"] = media.get("mime_type", "")
                elif kind == "location":
                    location = message.get("location") or {}
                    item["latitude"], item["longitude"] = str(location.get("latitude", "")), str(location.get("longitude", ""))
                elif kind == "button":
                    item["text"] = (message.get("button") or {}).get("text", "")
                else:
                    continue  # stickers, reactions, contacts: nothing the bot can act on
                found.append(item)
    return found


def meta_send(to: str, body: str) -> None:
    headers = {"Authorization": f"Bearer {os.environ['META_WHATSAPP_TOKEN']}"}
    for part in split_message(body):
        response = requests.post(
            f"{meta_api()}/{os.environ['META_PHONE_NUMBER_ID']}/messages",
            headers=headers,
            json={"messaging_product": "whatsapp", "to": to.removeprefix("whatsapp:").lstrip("+"),
                  "type": "text", "text": {"body": part}},
            timeout=20,
        )
        if not response.ok:
            try:
                error = response.json().get("error") or {}
            except ValueError:
                error = {}
            # 131047: they have not written to the bot in the last 24 hours, so Meta allows only templates
            logger.warning("Meta send failed with status %s: error %s, %s", response.status_code,
                           error.get("code"), error.get("message"))


def meta_fetch_media(url: str) -> bytes:
    if not url.startswith(META_MEDIA_PREFIX):
        raise ValueError("Media did not come from Meta")
    headers = {"Authorization": f"Bearer {os.environ['META_WHATSAPP_TOKEN']}"}
    info = requests.get(f"{meta_api()}/{url.removeprefix(META_MEDIA_PREFIX)}", headers=headers, timeout=20)
    info.raise_for_status()
    details = info.json()
    if int(details.get("file_size") or 0) > MAX_MEDIA_BYTES:
        raise ValueError("Media is too large")
    response = requests.get(details["url"], headers=headers, timeout=30)
    response.raise_for_status()
    if len(response.content) > MAX_MEDIA_BYTES:
        raise ValueError("Media is too large")
    return response.content


# ---------------------------------------------------------------------------
# Talking to the personal-number bridge (whatsapp-personal/bridge.js): an ordinary
# WhatsApp number linked by QR code, no Twilio or Meta account needed
# ---------------------------------------------------------------------------

def bridge_url() -> str:
    return os.environ["WHATSAPP_BRIDGE_URL"].rstrip("/")


def bridge_headers() -> dict:
    return {"X-Bridge-Secret": os.environ["WHATSAPP_BRIDGE_SECRET"]}


def bridge_location_prompt(body: str) -> tuple[str, str]:
    """(kind, language) when the bot is asking where someone is, else ("", "").
    The bridge then shows clear steps for sharing a location and a tap-to-choose city poll."""
    for lang, texts in TEXT.items():
        for kind in ("ask_location", "location_unknown"):
            if body.startswith(texts[kind]):
                return kind, lang
    return "", ""


_bridge_cities: Optional[list[str]] = None


def bridge_cities(limit: int = 8) -> list[str]:
    """The cities with the most hospitals in our list, for the location poll.
    Delhi's districts count as one "Delhi": a typed "Delhi" matches them all."""
    global _bridge_cities
    if _bridge_cities is None:
        counts: dict[str, int] = {}
        for h in load_hospitals():
            city = "Delhi" if "delhi" in h["city"].casefold() else h["city"]
            counts[city] = counts.get(city, 0) + 1
        _bridge_cities = [c for c, _ in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))][:limit]
    return _bridge_cities


def bridge_send(to: str, body: str) -> None:
    kind, lang = bridge_location_prompt(body)
    if kind and len(bridge_cities()) >= 2:
        try:
            response = requests.post(f"{bridge_url()}/send", headers=bridge_headers(), timeout=30,
                                     json={"to": to, "text": body, "kind": kind, "lang": lang,
                                           "choices": bridge_cities()})
        except requests.RequestException as e:
            logger.warning("WhatsApp bridge is not reachable: %s", type(e).__name__)
            return
        if not response.ok:
            logger.warning("WhatsApp bridge send failed with status %s: %s", response.status_code,
                           response.text[:200])
        return
    for part in split_message(body):
        try:
            response = requests.post(f"{bridge_url()}/send", headers=bridge_headers(),
                                     json={"to": to, "text": part}, timeout=30)
        except requests.RequestException as e:
            logger.warning("WhatsApp bridge is not reachable: %s", type(e).__name__)
            return
        if not response.ok:
            # 403: that person never messaged the bot, so the bridge will not write to them first
            logger.warning("WhatsApp bridge send failed with status %s: %s", response.status_code,
                           response.text[:200])
            if response.status_code == 403:
                return


def bridge_fetch_media(url: str) -> bytes:
    if not url.startswith(f"{bridge_url()}/media/"):
        raise ValueError("Media did not come from the WhatsApp bridge")
    response = requests.get(url, headers=bridge_headers(), timeout=30)
    response.raise_for_status()
    if len(response.content) > MAX_MEDIA_BYTES:
        raise ValueError("Media is too large")
    return response.content


# ---------------------------------------------------------------------------
# Saved state
# ---------------------------------------------------------------------------

class BotStore:
    """Conversations, donors and requests waiting for a volunteer, kept in one JSON file."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.lock = threading.RLock()
        self._sender_locks: dict[str, threading.Lock] = {}
        self.data = {"conversations": {}, "donors": {}, "pending": {}, "approved": {}, "profiles": {},
                     "reminders": {}, "next_ref": 1}
        if self.path.is_file():
            self.data.update(json.loads(self.path.read_text(encoding="utf-8")))

    def save(self) -> None:
        with self.lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temp = self.path.with_suffix(".tmp")
            temp.write_text(json.dumps(self.data, ensure_ascii=False, indent=1), encoding="utf-8")
            temp.replace(self.path)

    def sender_lock(self, sender: str) -> threading.Lock:
        with self.lock:
            return self._sender_locks.setdefault(sender, threading.Lock())

    def conversation(self, sender: str) -> dict:
        with self.lock:
            return self.data["conversations"].setdefault(
                sender, {"step": "new", "lang": None, "consent": False, "fails": 0}
            )

    def add_pending(self, entry: dict) -> str:
        with self.lock:
            ref = f"P{self.data['next_ref']}"
            self.data["next_ref"] += 1
            self.data["pending"][ref] = entry
            self.save()
            return ref


# ---------------------------------------------------------------------------
# The conversation
# ---------------------------------------------------------------------------

@dataclass
class BotServices:
    send: Callable[[str, str], None]                # (to, text)
    fetch_media: Callable[[str], bytes]             # (url)
    read_document: Callable[[bytes, str], str]      # (content, mime type) -> text
    transcribe: Callable[[bytes, str], str]         # (audio, mime type) -> text
    extract_fields: Callable[[str], bs.BloodRequestFields]
    answer: Callable[[str, str], str]               # (text, language) -> simple explanation
    record_response: Callable[[str, dict], bool]    # (request id, donor) -> newly recorded?
    forget_responses: Callable[[str], None] = lambda phone: None  # (phone) drop bot-made acceptances
    find_account: Callable[[str, str], Optional[dict]] = lambda phone, role: None  # (phone, role) -> website account
    # Basic details kept per phone and role (Neon bot_profiles table; see backend/bot_profiles.py)
    find_profile: Callable[[str, str], Optional[dict]] = lambda phone, role: None  # (phone, role) -> profile
    save_profile: Callable[[dict], None] = lambda profile: None
    delete_profiles: Callable[[str], None] = lambda phone: None                  # (phone) both roles
    on_saved: Callable[[str], None] = lambda req_id: None  # (request id) alert in-app donors and the NGO
    volunteers: tuple[str, ...] = ()
    # Upcoming dated visits in a report: (document, language) -> [{"what", "date", "time"}]
    find_appointments: Callable[[str, str], list] = lambda text, lang: []
    hospitals: list[dict] = field(default_factory=load_hospitals)
    helpline: str = ""
    clock: Callable[[], float] = time.time


class Bot:
    def __init__(self, services: BotServices, store: BotStore):
        self.services = services
        self.store = store
        self._seen_messages: OrderedDict[str, None] = OrderedDict()
        self._recent: dict[str, list[float]] = {}

    # -- entry point --------------------------------------------------------

    def handle_message(self, sender: str, text: str = "", media_url: str = "", media_type: str = "",
                       latitude: str = "", longitude: str = "", message_id: str = "") -> None:
        if self._already_handled(message_id):
            return
        # All shared state is changed under store.lock; _slow() lets go of it during Gemini
        # and media calls. Lock order is sender lock, then store lock: code holding the store
        # lock may only try a sender lock without waiting (see _send_wave).
        with self.store.sender_lock(sender), self.store.lock:
            conv = self.store.conversation(sender)
            if self._over_limit(sender):
                return
            try:
                if latitude and longitude and conv.get("consent"):
                    self._receive_location(sender, conv, float(latitude), float(longitude))
                else:
                    self._route(sender, conv, (text or "").strip(), media_url or "", media_type or "")
            except Exception:
                # Never log the message itself: it can hold patient details.
                logger.exception("WhatsApp message failed at step %s", conv.get("step"))
                self._say(sender, conv, "error")
            self.store.save()

    def _already_handled(self, message_id: str) -> bool:
        """Twilio can deliver a message twice; acting twice would double-submit a request."""
        if not message_id:
            return False
        with self.store.lock:
            if message_id in self._seen_messages:
                return True
            self._seen_messages[message_id] = None
            while len(self._seen_messages) > 1000:
                self._seen_messages.popitem(last=False)
        return False

    def _over_limit(self, sender: str) -> bool:
        if sender in self.services.volunteers:
            return False
        now = self.services.clock()
        hits = [t for t in self._recent.get(sender, []) if now - t < 3600]
        hits.append(now)
        self._recent[sender] = hits
        if len(hits) == MAX_MESSAGES_PER_HOUR + 1:
            self._say(sender, self.store.conversation(sender), "too_many")
        return len(hits) > MAX_MESSAGES_PER_HOUR

    def _route(self, sender: str, conv: dict, text: str, media_url: str, media_type: str) -> None:
        if sender in self.services.volunteers and self._volunteer_command(sender, text):
            return

        command = word(text)
        if command in STOP_WORDS:
            donor = self.store.data["donors"].get(sender)
            if donor:
                donor["alerts"] = False
            self._say(sender, conv, "stop")
            return
        if conv.get("consent") and command in STATUS_WORDS:
            self._send_status(sender, conv)
            return
        if conv.get("consent") and command in DONE_WORDS:
            self._family_done(sender, conv)
            return
        if conv.get("consent") and command in DELETE_WORDS:
            conv["step_before_delete"] = conv["step"]
            self._go(conv, "delete_confirm")
            self._say(sender, conv, "ask_delete")
            return
        if conv.get("consent") and command in REMINDER_WORDS:
            self._show_reminders(sender, conv)
            return
        if command in HELP_WORDS and conv.get("lang"):
            self._hand_over(sender, conv, "asked for help")
            return
        if command in LANGUAGE_WORDS:
            self._go(conv, "language")
            self.services.send(sender, LANGUAGE_MENU)
            return
        if command in MENU_WORDS and conv.get("consent"):
            self._show_menu(sender, conv)
            return

        step = conv["step"]
        if step in ("new", "language", "consent"):
            getattr(self, f"_step_{step}")(sender, conv, text, media_url, media_type)
            return

        # Voice notes work at every later step: from here on they are just text.
        if media_type.startswith("audio/"):
            audio = self._slow(self.services.fetch_media, media_url)
            text = self._slow(self.services.transcribe, audio, media_type).strip()
            media_url = media_type = ""
            if not text:
                self._say(sender, conv, "unreadable")
                return

        getattr(self, f"_step_{step}")(sender, conv, text, media_url, media_type)

    # -- shared -------------------------------------------------------------

    def _slow(self, call: Callable, *args):
        """Run a call that takes seconds without holding up everyone else's messages.
        This sender's lock stays held, so their own conversation cannot change meanwhile."""
        self.store.lock.release()
        try:
            return call(*args)
        finally:
            self.store.lock.acquire()

    def _t(self, conv: dict, key: str, **values) -> str:
        return TEXT[conv.get("lang") or "en"][key].format(**values)

    def _say(self, sender: str, conv: dict, key: str, **values) -> None:
        self.services.send(sender, self._t(conv, key, **values))

    def _go(self, conv: dict, step: str) -> None:
        conv["step"] = step
        conv["fails"] = 0

    def _show_menu(self, sender: str, conv: dict) -> None:
        for key in ("draft", "field", "pending_input", "conflict", "needs_review", "saved_fill"):
            conv.pop(key, None)
        self._go(conv, "menu")
        self._say(sender, conv, "menu")

    def _retry(self, sender: str, conv: dict, key: str, **values) -> None:
        """Ask again; after repeated failures a person takes over."""
        conv["fails"] = conv.get("fails", 0) + 1
        if conv["fails"] >= MAX_FAILS:
            self._hand_over(sender, conv, f"got stuck at step {conv['step']}")
            return
        self.services.send(sender, f"{self._t(conv, 'not_understood')}\n\n{self._t(conv, key, **values)}")

    def _hand_over(self, sender: str, conv: dict, reason: str) -> None:
        self._notify_volunteers(f"🙋 {sender.removeprefix('whatsapp:')} {reason}. Please contact them.")
        self._say(sender, conv, "handover")
        self._go(conv, "menu")

    def _notify_volunteers(self, text: str) -> None:
        if not self.services.volunteers:
            logger.warning("WHATSAPP_VOLUNTEERS is not set: a volunteer message was not delivered")
        for volunteer in self.services.volunteers:
            self.services.send(volunteer, text)

    def _read_input(self, sender: str, conv: dict, text: str, media_url: str, media_type: str) -> str:
        """The text of a typed message, or of a photo, PDF or voice note."""
        if not media_url:
            return text
        self._say(sender, conv, "reading")
        content = self._slow(self.services.fetch_media, media_url)
        if media_type.startswith("audio/"):
            return self._slow(self.services.transcribe, content, media_type).strip()
        try:
            return (self._slow(self.services.read_document, content, media_type) or "").strip()
        except Exception:
            logger.warning("Could not read an uploaded document of type %s", media_type)
            return ""

    # -- first contact ------------------------------------------------------

    def _step_new(self, sender, conv, text, media_url, media_type):
        conv["lang"] = detect_language(text)
        has_request = bool(media_url) or looks_like_request(text)
        if has_request:
            conv["pending_input"] = {"text": text, "media_url": media_url, "media_type": media_type}
            if text and not conv["lang"]:
                conv["lang"] = "en"
        if conv["lang"]:
            self._go(conv, "consent")
            self._say(sender, conv, "consent")
        else:
            self._go(conv, "language")
            self.services.send(sender, LANGUAGE_MENU)

    def _step_language(self, sender, conv, text, media_url, media_type):
        answer = word(text)
        choice = {"1": "en", "english": "en", "2": "hi", "हिंदी": "hi", "hindi": "hi",
                  "3": "te", "తెలుగు": "te", "telugu": "te"}.get(answer)
        if not choice:  # short or misspelt forms: "eng", "Hin", "telgu", "हिन्दी"
            choice = next((code for prefixes, code in ((("en",), "en"), (("hin", "हिं", "हिन्"), "hi"),
                                                         (("tel", "te", "తెలు"), "te"))
                           if answer.startswith(prefixes)), None)
        if not choice:
            conv["fails"] = conv.get("fails", 0) + 1
            self.services.send(sender, LANGUAGE_MENU)
            return
        conv["lang"] = choice
        if conv.get("consent"):
            self._show_menu(sender, conv)
        else:
            self._go(conv, "consent")
            self._say(sender, conv, "consent")

    def _step_consent(self, sender, conv, text, media_url, media_type):
        if is_no(text):
            lang = conv.get("lang")
            with self.store.lock:
                self.store.data["conversations"].pop(sender, None)
            self.services.send(sender, TEXT[lang or "en"]["consent_no"])
            return
        if not is_yes(text):
            self._retry(sender, conv, "consent")
            return
        conv["consent"] = True
        pending = conv.pop("pending_input", None)
        if pending:
            self._go(conv, "patient_input")
            self._step_patient_input(sender, conv, pending["text"], pending["media_url"], pending["media_type"])
        else:
            self._show_menu(sender, conv)

    def _step_menu(self, sender, conv, text, media_url, media_type):
        choice = word(text)
        if media_url or looks_like_request(text):
            self._go(conv, "patient_input")
            self._step_patient_input(sender, conv, text, media_url, media_type)
        elif choice == "1" or PATIENT_WORDS.search(text):
            self._choose_role(sender, conv, "patient")
        elif choice == "2" or DONATE_WORDS.search(text):
            self._choose_role(sender, conv, "donor")
        elif choice in GREETINGS:
            self._say(sender, conv, "menu")
        else:
            self._retry(sender, conv, "menu")

    # -- location -----------------------------------------------------------

    def _choose_role(self, sender: str, conv: dict, role: str) -> None:
        """Look the person up by phone number; ask only for the details we do not have yet."""
        conv["role"] = role
        profile = self._known_profile(sender, role)
        missing = self._missing_profile_fields(role, profile)
        if not missing:
            self._say(sender, conv, "welcome_back", name=profile["name"])
            self._continue_after_profile(sender, conv)
            return
        conv["profile"] = {**profile, "phone": sender.removeprefix("whatsapp:"), "role": role}
        self._go(conv, "profile")
        intro = self._t(conv, f"profile_intro_{role}")
        self.services.send(sender, f"{intro}\n\n{self._t(conv, PROFILE_QUESTIONS[role][missing[0]])}")

    def _continue_after_profile(self, sender: str, conv: dict) -> None:
        if conv.get("location"):
            self._after_location(sender, conv)
        else:
            self._go(conv, "location")
            self._say(sender, conv, "ask_location")

    # -- basic details (profile) ----------------------------------------------

    @staticmethod
    def _missing_profile_fields(role: str, profile: dict) -> list[str]:
        return [name for name in PROFILE_QUESTIONS[role] if profile.get(name) in (None, "")]

    def _known_profile(self, sender: str, role: str) -> dict:
        """This number's saved details: kept here, else in the database, else from a website account."""
        key = f"{role}:{sender}"
        if self.store.data["profiles"].get(key):
            return self.store.data["profiles"][key]
        phone = sender.removeprefix("whatsapp:")
        try:
            found = self._slow(self.services.find_profile, phone, role)
        except Exception:
            logger.warning("Profile lookup failed; asking for the details instead")
            found = None
        if found:
            self.store.data["profiles"][key] = found
            return found
        account = self._slow(self.services.find_account, phone, role)
        if account and account.get("role") == role:
            # A website account has a name and blood group, but no age or medical details.
            partial = {"name": (account.get("name") or "")[:80],
                       "blood_group": bs.normalize_blood_group(account.get("blood_group"))}
            return {name: value for name, value in partial.items() if value}
        return {}

    def _save_profile(self, sender: str, profile: dict) -> None:
        self.store.data["profiles"][f"{profile['role']}:{sender}"] = profile
        try:
            self._slow(self.services.save_profile, dict(profile))
        except Exception:
            logger.warning("Could not save a profile to the database; it is kept in the bot for now")

    def _step_profile(self, sender, conv, text, media_url, media_type):
        role, profile = conv["role"], conv["profile"]
        name = self._missing_profile_fields(role, profile)[0]
        value = parse_profile_answer(name, text) if not media_url else None
        if value is None:
            self._retry(sender, conv, PROFILE_QUESTIONS[role][name])
            return
        profile[name] = value
        missing = self._missing_profile_fields(role, profile)
        if missing:
            self._go(conv, "profile")  # resets the failure count for the next question
            self._say(sender, conv, PROFILE_QUESTIONS[role][missing[0]])
            return
        conv.pop("profile")
        profile["lang"] = conv["lang"]
        if conv.get("nearest"):
            profile.setdefault("city", conv["nearest"]["city"])
        self._save_profile(sender, profile)
        self._say(sender, conv, "profile_saved")
        self._continue_after_profile(sender, conv)

    def _profile_learns_place(self, sender: str, conv: dict) -> None:
        """Add the city (and a typed pincode) from the location step to this person's profile."""
        profile = self.store.data["profiles"].get(f"{conv.get('role')}:{sender}")
        if not profile or not conv.get("nearest"):
            return
        place = {"city": conv["nearest"]["city"]}
        if conv.get("typed_pincode"):
            place["pincode"] = conv["typed_pincode"]
        if any(profile.get(k) != v for k, v in place.items()):
            self._save_profile(sender, {**profile, **place})

    def _receive_location(self, sender: str, conv: dict, lat: float, lng: float) -> None:
        """A shared WhatsApp location. It can arrive at any time, not only when asked for."""
        conv["location"] = {"lat": lat, "lng": lng}
        if conv["step"] == "location":
            self._after_location(sender, conv)
        else:
            self._tell_nearest(sender, conv)

    def _tell_nearest(self, sender: str, conv: dict) -> None:
        location = conv["location"]
        found = nearest_hospital(self.services.hospitals, location["lat"], location["lng"])
        if not found:
            return
        hospital, km = found
        conv["nearest"] = {"name": hospital["name"], "city": hospital["city"]}
        # City-level coordinates can't support a distance inside the same city.
        distance = f" (about {max(1, round(km))} km)" if hospital["exact"] or km > 50 else ""
        message = self._t(conv, "nearest", name=hospital["name"], city=hospital["city"], distance=distance)
        if km > FAR_HOSPITAL_KM:
            message += "\n" + self._t(conv, "nearest_far")
        self.services.send(sender, message)

    def _after_location(self, sender: str, conv: dict) -> None:
        if conv.get("location"):
            self._tell_nearest(sender, conv)
            self._profile_learns_place(sender, conv)
        if conv.get("role") == "donor":
            self._go(conv, "donor_menu")
            self.services.send(sender, self._donor_menu_text(sender, conv))
        else:
            self._go(conv, "patient_menu")
            self._say(sender, conv, "patient_menu")

    def _step_location(self, sender, conv, text, media_url, media_type):
        place = place_from_text(self.services.hospitals, text) if text else None
        if place:
            conv["location"] = place
            pincode = re.search(r"\b\d{6}\b", text)
            if pincode:
                conv["typed_pincode"] = pincode.group()
            self._after_location(sender, conv)
            return
        conv["fails"] = conv.get("fails", 0) + 1
        if conv["fails"] < MAX_FAILS:
            self._say(sender, conv, "location_unknown")
        elif conv.get("role") == "donor":
            # Alerts depend on knowing where a donor is, so a person has to help here.
            self._hand_over(sender, conv, "is a donor whose location the bot could not find")
        else:
            self._say(sender, conv, "no_location")
            self._after_location(sender, conv)

    def _step_patient_menu(self, sender, conv, text, media_url, media_type):
        choice = word(text)
        if media_url or looks_like_request(text):
            self._go(conv, "patient_input")
            self._step_patient_input(sender, conv, text, media_url, media_type)
        elif choice == "1":
            self._go(conv, "patient_input")
            self.services.send(sender, f"{self._t(conv, 'ask_request')}\n\n{self._t(conv, 'emergency')}")
        elif choice == "2":
            self._go(conv, "explain_input")
            self._say(sender, conv, "ask_explain")
        elif choice == "3":
            self._show_reminders(sender, conv)
        else:
            self._retry(sender, conv, "patient_menu")

    # -- patient or family --------------------------------------------------

    def _step_patient_input(self, sender, conv, text, media_url, media_type):
        document = self._read_input(sender, conv, text, media_url, media_type)
        if not document:
            self._retry(sender, conv, "unreadable")
            return

        fields = self._slow(self.services.extract_fields, document)
        draft = {name: value for name, value in fields.model_dump().items() if value is not None}

        # "SOS" on a prescription means "when needed", not an emergency deadline.
        if SOS_WORD.search(document):
            without_sos = SOS_WORD.sub(" ", document)
            if not bs.normalize_date(without_sos):
                draft.pop("required_by_date", None)
                if draft.get("urgency_level") == "Critical":
                    draft.pop("urgency_level")
        if draft.get("required_by_date", "9999") < date.today().isoformat():
            draft.pop("required_by_date")

        groups = blood_groups_in(document)
        if len(groups) > 1:
            draft.pop("blood_group_required", None)
            conv["conflict"] = groups

        # Who the patient is comes from their basic details, not from the slip.
        profile = self.store.data["profiles"].get(f"patient:{sender}") or {}
        first, _, last = (profile.get("name") or "").partition(" ")
        known = {"patient_first_name": first or None, "patient_last_name": last or None,
                 "age": profile.get("age"), "diagnosis_reason": profile.get("diagnosis"),
                 "gender": (profile.get("gender") or "").capitalize() or None}
        for name, value in known.items():
            if value is not None and draft.get(name) is None:
                draft[name] = value

        conv["draft"] = draft
        self._offer_saved(sender, conv)

    def _summary(self, conv: dict, values: Optional[dict] = None) -> str:
        labels = SUMMARY_LABELS[conv["lang"]]
        values = conv["draft"] if values is None else values
        return "\n".join(
            f"- {labels[name]}: {values[name]}" for name in REQUIRED_FIELDS if values.get(name) is not None
        )

    def _saved_details(self, sender: str, conv: dict) -> dict:
        """Details from this number's last request, or else from its website account."""
        if conv.get("saved"):
            return conv["saved"]
        profile = self.store.data["profiles"].get(f"patient:{sender}") or {}
        if bs.normalize_blood_group(profile.get("blood_group")):
            # Patients needing regular transfusions (thalassemia) need their own group.
            return {"blood_group_required": profile["blood_group"]}
        account = self._slow(self.services.find_account, sender.removeprefix("whatsapp:"), "patient")
        if not account:
            return {}
        saved = {"attendant_contact": valid_mobile(account.get("phone"))}
        if account.get("role") == "patient":
            # A donor account's blood group is the donor's, not the patient's.
            saved["blood_group_required"] = bs.normalize_blood_group(account.get("blood_group"))
        return {name: value for name, value in saved.items() if value}

    def _offer_saved(self, sender: str, conv: dict) -> None:
        """Offer saved details for whatever the message left out; nothing is used without a yes."""
        fill = {
            name: value for name, value in self._saved_details(sender, conv).items()
            if conv["draft"].get(name) is None and not (name == "blood_group_required" and conv.get("conflict"))
        }
        if not fill:
            self._confirm_or_continue(sender, conv)
            return
        conv["saved_fill"] = fill
        self._go(conv, "patient_saved")
        self._say(sender, conv, "use_saved", summary=self._summary(conv, fill))

    def _step_patient_saved(self, sender, conv, text, media_url, media_type):
        fill = conv.get("saved_fill") or {}
        if is_yes(text):
            conv["draft"].update(fill)
        elif not is_no(text):
            self._retry(sender, conv, "use_saved", summary=self._summary(conv, fill))
            return
        conv.pop("saved_fill", None)
        self._confirm_or_continue(sender, conv)

    def _confirm_or_continue(self, sender: str, conv: dict) -> None:
        summary = self._summary(conv)
        if summary:
            self._go(conv, "patient_confirm")
            self._say(sender, conv, "understood", summary=summary)
        else:
            self._say(sender, conv, "nothing_found")
            self._ask_next_field(sender, conv)

    def _step_patient_confirm(self, sender, conv, text, media_url, media_type):
        if is_yes(text):
            self._ask_next_field(sender, conv)
        elif is_no(text):
            self._go(conv, "patient_change")
            self._say(sender, conv, "ask_change")
        else:
            self._retry(sender, conv, "understood", summary=self._summary(conv))

    def _step_patient_change(self, sender, conv, text, media_url, media_type):
        document = self._read_input(sender, conv, text, media_url, media_type)
        if not document:
            self._retry(sender, conv, "ask_change")
            return
        changes = self._slow(self.services.extract_fields, document).model_dump()
        changed = {k: v for k, v in changes.items() if v is not None}
        groups = blood_groups_in(document)
        if len(groups) == 1:
            changed["blood_group_required"] = groups[0]
            conv.pop("conflict", None)
        elif "blood_group_required" in changed:
            conv.pop("conflict", None)
        if not changed:
            self._retry(sender, conv, "ask_change")
            return
        conv["draft"].update(changed)
        self._confirm_or_continue(sender, conv)

    def _ask_next_field(self, sender: str, conv: dict) -> None:
        for name in REQUIRED_FIELDS:
            if conv["draft"].get(name) is None:
                conv["field"] = name
                conv["needs_review"] = True
                self._go(conv, "patient_field")
                self.services.send(sender, self._field_question(conv))
                return
        # Anything typed since the last summary gets one last look before it goes to a volunteer.
        if conv.pop("needs_review", False):
            self._confirm_or_continue(sender, conv)
        else:
            self._submit_request(sender, conv)

    def _field_question(self, conv: dict) -> str:
        if conv["field"] == "blood_group_required" and conv.get("conflict"):
            return self._t(conv, "conflict", options=" / ".join(conv["conflict"]))
        question = self._t(conv, conv["field"])
        if conv["field"] == "hospital_name" and conv.get("nearest"):
            question += "\n" + self._t(conv, "use_nearest", name=conv["nearest"]["name"])
        return question

    def _step_patient_field(self, sender, conv, text, media_url, media_type):
        name = conv["field"]
        value = None
        if name == "blood_group_required":
            value = bs.normalize_blood_group(text) or spoken_blood_group(text)
        elif name == "units_required":
            value = parse_units(text)
        elif name == "attendant_contact":
            value = valid_mobile(sender) if word(text) == "1" else valid_mobile(text)
        elif name == "required_by_date":
            value = parse_needed_by(text)
        elif name == "hospital_name" and word(text) == "1" and conv.get("nearest"):
            value = conv["nearest"]["name"]
            conv["draft"].setdefault("city_district", conv["nearest"]["city"])
        elif len(text) >= 2 and not media_url:
            value = text

        if value is None and "?" in text:
            # A question mid-request gets an answer, and the request carries on where it was.
            self.services.send(sender, self._slow(self.services.answer, text, conv["lang"]))
            self.services.send(sender, self._field_question(conv))
            return

        if value is None:
            conv["fails"] = conv.get("fails", 0) + 1
            if conv["fails"] >= MAX_FAILS:
                self._hand_over(sender, conv, f"could not answer: {name}")
                return
            self.services.send(sender, f"{self._t(conv, 'not_understood')}\n\n{self._field_question(conv)}")
            return

        conv["draft"][name] = value
        if name == "blood_group_required":
            conv.pop("conflict", None)
        self._ask_next_field(sender, conv)

    def _submit_request(self, sender: str, conv: dict) -> None:
        fields = bs.finalize_fields(bs.BloodRequestFields(**conv["draft"]))
        report = bs.validate_blood_request(fields, conv["lang"])
        if not report.is_complete:
            self._hand_over(sender, conv, "has a request the bot could not complete")
            return

        duplicate = self._find_duplicate(fields)
        if duplicate:
            self._say(sender, conv, "duplicate", ref=duplicate)
            self._show_menu_quietly(conv)
            return

        ref = self.store.add_pending({
            "sender": sender, "lang": conv["lang"], "fields": fields.model_dump(),
            "created": self.services.clock(), "reminded": False,
        })
        conv["saved"] = {name: getattr(fields, name) for name in SAVED_FIELDS if getattr(fields, name)}
        listed = "yes" if self._find_hospitals(fields, exact_only=True) else "NO, check it first"
        patient = ", ".join(str(v) for v in (
            " ".join(filter(None, (fields.patient_first_name, fields.patient_last_name))),
            fields.age, fields.diagnosis_reason) if v)
        self._notify_volunteers(
            f"🩸 New blood request {ref}\n"
            + (f"Patient: {patient}\n" if patient else "")
            + f"{fields.blood_group_required}, {fields.units_required} unit(s)\n"
            f"{fields.hospital_name}, {fields.city_district}\n"
            f"Needed by {fields.required_by_date}\n"
            f"In our hospital list: {listed}\n"
            f"Call {fields.attendant_contact} to confirm.\n\n"
            f"Reply APPROVE {ref} or REJECT {ref}"
        )
        self.services.send(sender, f"{self._t(conv, 'submitted', ref=ref)}\n\n{self._t(conv, 'emergency')}")
        self._show_menu_quietly(conv)

    def _find_duplicate(self, fields: bs.BloodRequestFields) -> Optional[str]:
        """The same request is often forwarded by several relatives."""
        def key(values: dict) -> tuple:
            return (values.get("attendant_contact"), values.get("blood_group_required"),
                    (values.get("hospital_name") or "").casefold())

        wanted = key(fields.model_dump())
        for ref, entry in self.store.data["pending"].items():
            if key(entry["fields"]) == wanted:
                return ref
        for req_id, entry in self.store.data["approved"].items():
            if entry.get("status") == "open" and key(entry["fields"]) == wanted:
                return req_id
        return None

    def _show_menu_quietly(self, conv: dict) -> None:
        for key in ("draft", "field", "conflict", "needs_review", "saved_fill"):
            conv.pop(key, None)
        self._go(conv, "menu")

    # -- donor --------------------------------------------------------------

    def _donor_menu_text(self, sender: str, conv: dict) -> str:
        donor = self.store.data["donors"].get(sender)
        if not donor:
            return self._t(conv, "donor_menu")
        toggle = self._t(conv, "turn_off" if donor.get("alerts") else "turn_on")
        return self._t(conv, "donor_home", name=donor["name"], toggle=toggle)

    def _step_donor_menu(self, sender, conv, text, media_url, media_type):
        choice = word(text)
        donor = self.store.data["donors"].get(sender)
        profile = self.store.data["profiles"].get(f"donor:{sender}")
        if choice == "1" and profile and profile.get("name") and profile.get("gender"):
            # Name, blood group and gender are known from the basic details.
            conv["donor"] = {"name": profile["name"], "gender": profile["gender"], "lang": conv["lang"]}
            if profile.get("infections") == "Yes":
                conv["donor"].update(blood_group=profile.get("blood_group"), eligible=False, alerts=False)
                self._save_donor(sender, conv)
                self._say(sender, conv, "donor_not_now")
                self._show_menu(sender, conv)
            elif bs.normalize_blood_group(profile.get("blood_group")):
                conv["donor"]["blood_group"] = profile["blood_group"]
                self._go(conv, "donor_last")
                self._say(sender, conv, "donor_last")
            else:  # they did not know it: donors cannot be matched without one
                self._go(conv, "donor_group")
                self._say(sender, conv, "donor_group")
        elif choice == "1":
            account = self._slow(self.services.find_account, sender.removeprefix("whatsapp:"), "donor")
            group = bs.normalize_blood_group((account or {}).get("blood_group"))
            if account and account.get("name") and group:
                conv["donor"] = {"name": account["name"][:80], "blood_group": group, "lang": conv["lang"]}
                self._go(conv, "donor_account")
                self._say(sender, conv, "use_account", name=conv["donor"]["name"], group=group)
            else:
                self._go(conv, "donor_name")
                self._say(sender, conv, "donor_name")
        elif choice == "2":
            self._go(conv, "explain_input")
            self._say(sender, conv, "ask_doubt")
        elif choice == "3" and donor:
            donor["alerts"] = not donor.get("alerts")
            self._say(sender, conv, "alerts_on" if donor["alerts"] else "alerts_paused")
            self._show_menu(sender, conv)
        else:
            conv["fails"] = conv.get("fails", 0) + 1
            if conv["fails"] >= MAX_FAILS:
                self._hand_over(sender, conv, f"got stuck at step {conv['step']}")
            else:
                self.services.send(sender, f"{self._t(conv, 'not_understood')}\n\n{self._donor_menu_text(sender, conv)}")

    def _step_donor_account(self, sender, conv, text, media_url, media_type):
        if is_yes(text):
            self._go(conv, "donor_gender")
            self._say(sender, conv, "donor_gender")
        elif is_no(text):
            conv.pop("donor", None)
            self._go(conv, "donor_name")
            self._say(sender, conv, "donor_name")
        else:
            self._retry(sender, conv, "use_account", name=conv["donor"]["name"], group=conv["donor"]["blood_group"])

    def _step_donor_name(self, sender, conv, text, media_url, media_type):
        if len(text) < 2:
            self._retry(sender, conv, "donor_name")
            return
        conv["donor"] = {"name": text[:80], "lang": conv["lang"]}
        self._go(conv, "donor_group")
        self._say(sender, conv, "donor_group")

    def _step_donor_group(self, sender, conv, text, media_url, media_type):
        group = bs.normalize_blood_group(text)
        if not group:
            self._retry(sender, conv, "donor_group")
            return
        conv["donor"]["blood_group"] = group
        profile = self.store.data["profiles"].get(f"donor:{sender}")
        if profile and profile.get("blood_group") != group:
            self._save_profile(sender, {**profile, "blood_group": group})
        if conv["donor"].get("gender"):
            self._go(conv, "donor_last")
            self._say(sender, conv, "donor_last")
        else:
            self._go(conv, "donor_gender")
            self._say(sender, conv, "donor_gender")

    def _step_donor_gender(self, sender, conv, text, media_url, media_type):
        choice = {"1": "male", "male": "male", "पुरुष": "male", "పురుషుడు": "male",
                  "2": "female", "female": "female", "महिला": "female", "స్త్రీ": "female"}.get(word(text))
        if not choice:
            self._retry(sender, conv, "donor_gender")
            return
        conv["donor"]["gender"] = choice
        self._go(conv, "donor_last")
        self._say(sender, conv, "donor_last")

    def _step_donor_last(self, sender, conv, text, media_url, media_type):
        if is_no(text) or word(text) == "never":
            conv["donor"]["last_donation"] = None
        else:
            value = bs.normalize_date(DATE_WORDS.get(word(text), text))
            if not value or value > date.today().isoformat():
                self._retry(sender, conv, "donor_last")
                return
            conv["donor"]["last_donation"] = value
        self._go(conv, "donor_check")
        self._say(sender, conv, "donor_check")

    def _step_donor_check(self, sender, conv, text, media_url, media_type):
        donor = conv["donor"]
        if is_no(text):
            donor.update(eligible=False, alerts=False)
            self._save_donor(sender, conv)
            self._say(sender, conv, "donor_not_now")
            self._show_menu(sender, conv)
        elif is_yes(text):
            donor["eligible"] = True
            if can_donate_today(donor):
                self._say(sender, conv, "donor_maybe")
            else:
                self._say(sender, conv, "donor_wait", date=next_donation_date(donor))
            self._go(conv, "donor_alerts")
            self._say(sender, conv, "donor_alerts")
        else:
            self._retry(sender, conv, "donor_check")

    def _step_donor_alerts(self, sender, conv, text, media_url, media_type):
        if is_yes(text):
            conv["donor"]["alerts"] = True
            key = "alerts_on"
        elif is_no(text):
            conv["donor"]["alerts"] = False
            key = "alerts_off"
        else:
            self._retry(sender, conv, "donor_alerts")
            return
        self._save_donor(sender, conv)
        self._say(sender, conv, key)
        self._show_menu(sender, conv)

    def _save_donor(self, sender: str, conv: dict) -> None:
        donor = conv.pop("donor")
        donor.update(conv.get("location") or {})
        donor["city"] = (conv.get("nearest") or {}).get("city", "")
        with self.store.lock:
            self.store.data["donors"][sender] = donor

    def _step_donor_alert(self, sender, conv, text, media_url, media_type):
        req_id = conv.get("alert")
        if not is_yes(text) and not is_no(text):
            conv["fails"] = conv.get("fails", 0) + 1
            if conv["fails"] < MAX_FAILS:
                self.services.send(sender, TEXT[conv.get("lang") or "en"]["not_understood"])
                return
            # They have moved on: treat the alert as unanswered and handle the message where they were.
            conv.pop("alert", None)
            self._go(conv, conv.pop("step_before_alert", "menu"))
            getattr(self, f"_step_{conv['step']}")(sender, conv, text, media_url, media_type)
            return

        conv.pop("alert", None)
        self._go(conv, conv.pop("step_before_alert", "menu"))
        if is_no(text):
            self._say(sender, conv, "alert_no")
            return

        entry = self.store.data["approved"].get(req_id)
        donor = self.store.data["donors"].get(sender)
        phone = sender.removeprefix("whatsapp:")
        if (not entry or entry.get("status") != "open" or not donor or not can_donate_today(donor)
                or not self.services.record_response(req_id, {**donor, "phone": phone})):
            self._say(sender, conv, "alert_closed")
            return

        entry["accepted"].append(sender)
        self._say(sender, conv, "alert_yes")
        self._notify_volunteers(f"✅ Donor for {req_id}: {donor['name']}, {donor['blood_group']}, {phone}")
        if entry["sender"]:
            self.services.send(entry["sender"], TEXT[entry["lang"]]["donor_found"].format(req_id=req_id))

        if len(entry["accepted"]) >= int(entry["fields"]["units_required"]):
            entry["status"] = "filled"
            if entry["sender"]:
                self.services.send(entry["sender"], TEXT[entry["lang"]]["filled"].format(req_id=req_id))
            self._notify_volunteers(f"🎉 {req_id} has enough donors. No more alerts will go out.")

    # -- report explanation --------------------------------------------------

    def _step_explain_input(self, sender, conv, text, media_url, media_type):
        document = self._read_input(sender, conv, text, media_url, media_type)
        if not document:
            self._retry(sender, conv, "unreadable")
            return
        self.services.send(sender, self._slow(self.services.answer, document, conv["lang"]))
        self._say(sender, conv, "doubt_more" if conv.get("role") == "donor" else "explain_more")
        conv["fails"] = 0
        if conv.get("role") != "donor":
            self._offer_report_reminder(sender, conv, document)

    # -- reminders (medicines, appointments, transfusions) --------------------
    # Each reminder: {"what", "kind": daily|once|weeks, "time": "HH:MM", "date": next occurrence,
    # "weeks": n, "lang", "last": epoch of the last message sent (or of creation)}.
    # The bot only reminds what the person typed (or agreed to from a report); it never
    # suggests a medicine or dose.

    def _reminders(self, sender: str) -> list:
        return self.store.data.setdefault("reminders", {}).setdefault(sender, [])

    def _reminder_line(self, rem: dict, lang: str) -> str:
        values = {"what": rem["what"], "time": show_time(rem["time"], lang), "weeks": rem.get("weeks"),
                  "date": bs.display_date(rem.get("date"), lang) if rem.get("date") else ""}
        return TEXT[lang][f"r_item_{rem['kind']}"].format(**values)

    def _show_reminders(self, sender: str, conv: dict) -> None:
        lang = conv["lang"]
        items = [self._reminder_line(r, lang) for r in self._reminders(sender)]
        listing = self._t(conv, "reminders_list", items="\n".join(items)) if items else self._t(conv, "reminders_none")
        self._go(conv, "reminders")
        self.services.send(sender, f"{listing}\n\n{self._t(conv, 'reminders_menu')}")

    def _step_reminders(self, sender, conv, text, media_url, media_type):
        choice = word(text)
        if choice == "1":
            conv["new_reminder"] = {}
            self._go(conv, "r_what")
            self._say(sender, conv, "r_what")
        elif choice == "2":
            self.store.data.setdefault("reminders", {}).pop(sender, None)
            self._say(sender, conv, "r_cleared")
            self._go(conv, "patient_menu")
            self._say(sender, conv, "patient_menu")
        elif choice == "3":
            self._go(conv, "patient_menu")
            self._say(sender, conv, "patient_menu")
        else:
            self._retry(sender, conv, "reminders_menu")

    def _step_r_what(self, sender, conv, text, media_url, media_type):
        what = text.strip()
        if len(what) < 2 or media_url:
            self._retry(sender, conv, "r_what")
            return
        conv["new_reminder"] = {"what": what[:80]}
        self._go(conv, "r_repeat")
        self._say(sender, conv, "r_repeat")

    def _step_r_repeat(self, sender, conv, text, media_url, media_type):
        kind = {"1": "daily", "2": "once", "3": "weeks"}.get(word(text))
        if not kind:
            self._retry(sender, conv, "r_repeat")
            return
        conv["new_reminder"]["kind"] = kind
        if kind == "daily":
            self._go(conv, "r_time")
            self._say(sender, conv, "r_time")
        elif kind == "weeks":
            self._go(conv, "r_weeks")
            self._say(sender, conv, "r_weeks")
        else:
            self._go(conv, "r_date")
            self._say(sender, conv, "r_date")

    def _step_r_weeks(self, sender, conv, text, media_url, media_type):
        weeks = parse_units(text)
        if not weeks or weeks > 12:
            self._retry(sender, conv, "r_weeks")
            return
        conv["new_reminder"]["weeks"] = weeks
        self._go(conv, "r_date")
        self._say(sender, conv, "r_date")

    def _step_r_date(self, sender, conv, text, media_url, media_type):
        when = parse_needed_by(text)
        if not when:
            self._retry(sender, conv, "r_date")
            return
        conv["new_reminder"]["date"] = when
        self._go(conv, "r_time")
        self._say(sender, conv, "r_time")

    def _step_r_time(self, sender, conv, text, media_url, media_type):
        at = parse_time(text)
        if not at:
            self._retry(sender, conv, "r_time")
            return
        rem = {**conv.pop("new_reminder", {}), "time": at}
        self._save_reminder(sender, conv, rem)
        self._go(conv, "patient_menu")
        self._say(sender, conv, "patient_menu")

    def _save_reminder(self, sender: str, conv: dict, rem: dict) -> None:
        lang = conv["lang"]
        rem.update(lang=lang, last=self.services.clock())
        if rem["kind"] == "daily":
            rem["date"] = datetime.fromtimestamp(rem["last"]).date().isoformat()
        self._reminders(sender).append(rem)
        values = {"what": rem["what"], "time": show_time(rem["time"], lang), "weeks": rem.get("weeks"),
                  "date": bs.display_date(rem.get("date"), lang)}
        self._say(sender, conv, f"r_saved_{rem['kind']}", **values)

    def _offer_report_reminder(self, sender: str, conv: dict, document: str) -> None:
        """After explaining a report, offer to remind the person of a dated visit it mentions."""
        try:
            found = self._slow(self.services.find_appointments, document, conv["lang"]) or []
        except Exception:
            logger.warning("Could not look for dates in a report")
            return
        today = date.today().isoformat()
        upcoming = sorted((a for a in found if a.get("what") and (a.get("date") or "") >= today),
                          key=lambda a: a["date"])
        if not upcoming:
            return
        visit = upcoming[0]
        conv["offer_reminder"] = {"what": visit["what"][:80], "kind": "once", "date": visit["date"],
                                  "time": parse_time(visit.get("time") or "") or "09:00"}
        self._go(conv, "r_offer")
        self._say(sender, conv, "r_offer", what=visit["what"][:80],
                  date=bs.display_date(visit["date"], conv["lang"]))

    def _step_r_offer(self, sender, conv, text, media_url, media_type):
        offer = conv.pop("offer_reminder", None)
        self._go(conv, "explain_input")
        if offer and is_yes(text):
            self._save_reminder(sender, conv, offer)
        elif offer and is_no(text):
            self._say(sender, conv, "r_off")
        else:
            # Not an answer to the offer: treat it as the next report or question.
            self._step_explain_input(sender, conv, text, media_url, media_type)

    def _reminder_fires(self, rem: dict, day: date) -> list:
        """The (moment, message) pairs for one occurrence of a reminder."""
        at = datetime.combine(day, datetime.strptime(rem["time"], "%H:%M").time())
        if rem["kind"] == "daily":
            return [(at, "r_due_daily")]
        evening = datetime.combine(day - timedelta(days=1), datetime.strptime(EVENING_BEFORE, "%H:%M").time())
        morning = min(at.replace(hour=7, minute=0), at - timedelta(hours=1))
        return [(evening, "r_due_tomorrow"), (morning, "r_due_today")]

    def _send_due_reminders(self, now: float) -> None:
        now_dt = datetime.fromtimestamp(now)
        for sender, reminders in list(self.store.data.get("reminders", {}).items()):
            keep = []
            for rem in reminders:
                day = date.fromisoformat(rem["date"])
                last = datetime.fromtimestamp(rem.get("last", now))
                done = False
                for _ in range(400):  # catches up after the bot was off; bounded
                    fires = self._reminder_fires(rem, day)
                    for moment, key in fires:
                        if last < moment <= now_dt:
                            if (now_dt - moment).total_seconds() <= REMINDER_LATE_SECONDS:
                                lang = rem.get("lang") or "en"
                                self.services.send(sender, TEXT[lang][key].format(
                                    what=rem["what"], time=show_time(rem["time"], lang)))
                            last = moment
                    if max(m for m, _ in fires) > now_dt:
                        break
                    if rem["kind"] == "daily":
                        day += timedelta(days=1)
                    elif rem["kind"] == "weeks":
                        day += timedelta(weeks=rem.get("weeks") or 1)
                    else:
                        done = True
                        break
                rem["date"], rem["last"] = day.isoformat(), last.timestamp()
                if not done:
                    keep.append(rem)
            if keep:
                self.store.data["reminders"][sender] = keep
            else:
                self.store.data["reminders"].pop(sender, None)

    # -- volunteers ----------------------------------------------------------

    def _volunteer_command(self, sender: str, text: str) -> bool:
        match = re.fullmatch(r"(approve|reject|donated|close)\s+(\S+)", text.strip(), re.IGNORECASE)
        if not match:
            return False
        action, target = match.group(1).lower(), match.group(2)
        if action == "donated":
            self._mark_donated(sender, target)
        elif action == "close":
            self._close_request(target.upper(), sender)
        else:
            self._decide_request(sender, action, target.upper())
        return True

    def _decide_request(self, sender: str, action: str, ref: str) -> None:
        with self.store.lock:
            entry = self.store.data["pending"].get(ref)
            if entry is None:
                self.services.send(sender, f"No waiting request called {ref}.")
                return
            family, lang = entry["sender"], entry["lang"]
            if action == "reject":
                del self.store.data["pending"][ref]
            else:
                # Saved before it leaves the waiting list: if saving fails, it is still there.
                fields = bs.BloodRequestFields(**entry["fields"])
                req_id = bs.save_new_request(fields)
                approved = {"sender": family, "lang": lang, "fields": fields.model_dump(), "status": "open",
                            "alerted": [], "accepted": [], "wave": 0, "last_wave": 0.0}
                self.store.data["approved"][req_id] = approved
                del self.store.data["pending"][ref]

        if action == "reject":
            self.services.send(family, TEXT[lang]["rejected"].format(ref=ref))
            self.services.send(sender, f"{ref} rejected. The family has been told.")
            return

        try:
            self.services.on_saved(req_id)
        except Exception:
            logger.exception("on_saved hook failed for %s", req_id)

        report = bs.validate_blood_request(fields, lang)
        card = bs.generate_action_card(req_id, fields, report, lang)
        self.services.send(family, TEXT[lang]["approved"].format(req_id=req_id))
        self.services.send(family, card.whatsapp_broadcast_text)

        count = self._send_wave(req_id, approved)
        self.services.send(sender, f"{ref} approved as {req_id}. Alert sent to {count} donor(s).")

    def _send_wave(self, req_id: str, entry: dict) -> int:
        """Alert the next few best donors, not everyone: it avoids a crowd for two units."""
        fields = bs.BloodRequestFields(**entry["fields"])
        wanted = WAVE_SIZE * int(fields.units_required)
        sent = 0
        for number in self._rank_donors(entry, fields):
            if sent >= wanted:
                break
            # A donor whose message is being handled right now, or who is mid-conversation
            # (or answering another alert), would have their reply read as yes/no: skip them.
            lock = self.store.sender_lock(number)
            if not lock.acquire(blocking=False):
                continue
            try:
                conv = self.store.conversation(number)
                if conv["step"] not in ALERT_READY_STEPS:
                    continue
                conv["step_before_alert"] = conv["step"]
                conv["step"], conv["fails"], conv["alert"] = "donor_alert", 0, req_id
                entry["alerted"].append(number)
                donor = self.store.data["donors"][number]
                self.services.send(number, TEXT[donor.get("lang") or "en"]["alert"].format(
                    group=fields.blood_group_required, units=fields.units_required,
                    hospital=fields.hospital_name, city=fields.city_district, date=fields.required_by_date,
                ))
                sent += 1
            finally:
                lock.release()
        if sent:
            # Only a wave that reached someone counts; otherwise tick() tries again in a minute.
            entry["wave"] += 1
            entry["last_wave"] = self.services.clock()
        return sent

    def _rank_donors(self, entry: dict, fields: bs.BloodRequestFields) -> list[str]:
        """Suitable donors not yet alerted: same blood group first, then the closest."""
        ranked = []
        for number, donor in self.store.data["donors"].items():
            if (number in entry["alerted"] or number == entry["sender"] or not donor.get("alerts")
                    or not donor.get("eligible") or not can_donate_today(donor)):
                continue
            km = self._donor_distance(donor, fields)
            if not self._donor_is_near(donor, fields, km) or not self._compatible(donor["blood_group"], fields):
                continue
            exact = donor["blood_group"] == fields.blood_group_required
            ranked.append((not exact, km if km is not None else DONOR_RADIUS_KM, number))
        return [number for _, _, number in sorted(ranked)]

    def _find_hospitals(self, fields: bs.BloodRequestFields, exact_only: bool = False) -> list[dict]:
        city = (fields.city_district or "").casefold()
        name = (fields.hospital_name or "").casefold()
        in_city = [h for h in self.services.hospitals if h["city"].casefold() == city]
        named = [h for h in in_city if h["name"].casefold() in name or name in h["name"].casefold()]
        return named if exact_only or named else in_city

    def _donor_distance(self, donor: dict, fields: bs.BloodRequestFields) -> Optional[float]:
        hospitals = self._find_hospitals(fields)
        if "lat" not in donor or not hospitals:
            return None
        return min(distance_km(donor["lat"], donor["lng"], h["lat"], h["lng"]) for h in hospitals)

    @staticmethod
    def _donor_is_near(donor: dict, fields: bs.BloodRequestFields, km: Optional[float]) -> bool:
        city = (fields.city_district or "").casefold()
        place = (donor.get("city") or "").casefold()
        if city and place and (city in place or place in city):
            return True
        return km is not None and km <= DONOR_RADIUS_KM

    @staticmethod
    def _compatible(donor_group: str, fields: bs.BloodRequestFields) -> bool:
        component = (fields.component_required or "").casefold()
        if "platelet" in component or "plasma" in component or "ffp" in component or "sdp" in component:
            return True  # the blood bank decides for these components
        return donor_group in RED_CELL_DONORS.get(fields.blood_group_required, ())

    def _close_request(self, req_id: str, volunteer: str = "") -> None:
        entry = self.store.data["approved"].get(req_id)
        if not entry or entry.get("status") != "open":
            if volunteer:
                self.services.send(volunteer, f"No open request called {req_id}.")
            return
        entry["status"] = "closed"
        if entry["sender"]:
            self.services.send(entry["sender"], TEXT[entry["lang"]]["closed"].format(req_id=req_id))
        self._notify_volunteers(f"{req_id} is closed. No more alerts will go out.")

    # -- things people can ask for at any time ------------------------------

    def _send_status(self, sender: str, conv: dict) -> None:
        lines = [self._t(conv, "status_pending", ref=ref)
                 for ref, entry in self.store.data["pending"].items() if entry["sender"] == sender]
        lines += [
            self._t(conv, "status_open", req_id=req_id, accepted=len(entry["accepted"]),
                    units=entry["fields"]["units_required"])
            for req_id, entry in self.store.data["approved"].items()
            if entry["sender"] == sender and entry.get("status") == "open"
        ]
        lines += [
            self._t(conv, "filled", req_id=req_id)
            for req_id, entry in self.store.data["approved"].items()
            if entry["sender"] == sender and entry.get("status") == "filled"
        ]
        self.services.send(sender, "\n".join(lines) or self._t(conv, "status_none"))

    def _family_done(self, sender: str, conv: dict) -> None:
        open_requests = [req_id for req_id, entry in self.store.data["approved"].items()
                         if entry["sender"] == sender and entry.get("status") == "open"]
        if not open_requests:
            self._say(sender, conv, "status_none")
        for req_id in open_requests:
            self._close_request(req_id)

    def _step_delete_confirm(self, sender, conv, text, media_url, media_type):
        if is_no(text):
            self._go(conv, conv.pop("step_before_delete", "menu"))
            self._show_menu(sender, conv)
            return
        if not is_yes(text):
            self._retry(sender, conv, "ask_delete")
            return

        lang = conv.get("lang") or "en"
        data = self.store.data
        with self.store.lock:
            data["conversations"].pop(sender, None)
            data["donors"].pop(sender, None)
            data.setdefault("reminders", {}).pop(sender, None)
            for role in PROFILE_QUESTIONS:
                data["profiles"].pop(f"{role}:{sender}", None)
            for ref in [r for r, e in data["pending"].items() if e["sender"] == sender]:
                del data["pending"][ref]
            saved = []
            for req_id, entry in data["approved"].items():
                if entry["sender"] == sender:
                    entry.update(sender="", status="closed")
                    saved.append(req_id)
                # As a donor, their number is also kept against requests they were alerted to.
                entry["alerted"] = [n for n in entry["alerted"] if n != sender]
                entry["accepted"] = [n for n in entry["accepted"] if n != sender]
        self.services.forget_responses(sender.removeprefix("whatsapp:"))
        try:
            self.services.delete_profiles(sender.removeprefix("whatsapp:"))
        except Exception:
            logger.warning("Could not delete a profile from the database")
        if saved:
            self._notify_volunteers("🗑 A family deleted their data. Please remove: " + ", ".join(saved))
        self.services.send(sender, TEXT[lang]["deleted"])

    # -- timed follow-ups -----------------------------------------------------

    def tick(self) -> None:
        """Run about once a minute: nudge volunteers and move requests to the next wave."""
        with self.store.lock:
            self._tick()

    def _tick(self) -> None:
        now = self.services.clock()
        self._send_due_reminders(now)
        today = date.today().isoformat()
        data = self.store.data
        for entry in data["approved"].values():
            # Past its date a request stops counting as open (status, duplicates, alerts).
            if entry.get("status") in ("open", "filled") and (entry["fields"].get("required_by_date") or today) < today:
                entry["status"] = "expired"

        for ref, entry in list(data["pending"].items()):
            if not entry.get("reminded") and now - entry.get("created", now) >= VOLUNTEER_REMINDER_SECONDS:
                entry["reminded"] = True
                self._notify_volunteers(f"⏰ {ref} has been waiting 30 minutes. Reply APPROVE {ref} or REJECT {ref}")
                message = TEXT[entry["lang"]]["still_waiting"].format(ref=ref)
                if self.services.helpline:
                    message += "\n" + TEXT[entry["lang"]]["helpline"].format(phone=self.services.helpline)
                message += "\n\n" + TEXT[entry["lang"]]["emergency"]
                self.services.send(entry["sender"], message)

        for req_id, entry in list(data["approved"].items()):
            if entry.get("status") != "open" or now - entry.get("last_wave", now) < WAVE_SECONDS:
                continue
            if entry["wave"] >= MAX_WAVES:
                continue
            if self._send_wave(req_id, entry) == 0 and not self._rank_donors(entry, bs.BloodRequestFields(**entry["fields"])):
                entry["wave"] = MAX_WAVES
                self._notify_volunteers(f"⚠️ No more donors to alert for {req_id}. Please arrange this by phone.")
        self.store.save()


    def _mark_donated(self, sender: str, phone: str) -> None:
        digits = re.sub(r"\D", "", phone)[-10:]
        for number, donor in self.store.data["donors"].items():
            if re.sub(r"\D", "", number).endswith(digits) and len(digits) == 10:
                donor["last_donation"] = date.today().isoformat()
                self.services.send(number, TEXT[donor.get("lang") or "en"]["thanks_donated"].format(
                    date=next_donation_date(donor)))
                self.services.send(sender, f"Recorded a donation for {donor['name']}.")
                return
        self.services.send(sender, f"No registered donor with number {phone}.")


# Recipient -> donor groups that can give red cells.
RED_CELL_DONORS = {
    "O-": {"O-"},
    "O+": {"O-", "O+"},
    "A-": {"O-", "A-"},
    "A+": {"O-", "O+", "A-", "A+"},
    "B-": {"O-", "B-"},
    "B+": {"O-", "O+", "B-", "B+"},
    "AB-": {"O-", "A-", "B-", "AB-"},
    "AB+": {"A+", "A-", "B+", "B-", "AB+", "AB-", "O+", "O-"},
}
