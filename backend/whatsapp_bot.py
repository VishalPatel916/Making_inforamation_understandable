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
from datetime import date, timedelta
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
        "patient_menu": "How can we help?\n1. I need blood\n2. Explain my report",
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
        "thanks_donated": "Thank you for donating. You may be able to donate again after {date}.",
        "ask_explain": "Send a photo of your report, or type your question.",
        "explain_more": "This is not medical advice. Please ask your doctor.\n\nSend another report or question, or type *menu*.",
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
        "patient_menu": "हम कैसे मदद करें?\n1. मुझे खून चाहिए\n2. मेरी रिपोर्ट समझाएँ",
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
        "thanks_donated": "रक्तदान के लिए धन्यवाद। आप शायद {date} के बाद फिर रक्तदान कर सकते हैं।",
        "ask_explain": "अपनी रिपोर्ट की फ़ोटो भेजें या अपना सवाल लिखें।",
        "explain_more": "यह चिकित्सीय सलाह नहीं है। कृपया अपने डॉक्टर से पूछें।\n\nदूसरी रिपोर्ट या सवाल भेजें, या *menu* लिखें।",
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
        "patient_menu": "మేము ఎలా సహాయం చేయాలి?\n1. నాకు రక్తం కావాలి\n2. నా రిపోర్ట్ వివరించండి",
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
        "thanks_donated": "రక్తదానం చేసినందుకు ధన్యవాదాలు. మీరు {date} తర్వాత మళ్ళీ చేయగలరు అనిపిస్తోంది.",
        "ask_explain": "మీ రిపోర్ట్ ఫోటో పంపండి లేదా మీ ప్రశ్న టైప్ చేయండి.",
        "explain_more": "ఇది వైద్య సలహా కాదు. దయచేసి మీ డాక్టర్‌ను అడగండి.\n\nమరో రిపోర్ట్ లేదా ప్రశ్న పంపండి, లేదా *menu* అని పంపండి.",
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


def parse_units(text: str) -> Optional[int]:
    match = re.search(r"\d+", text)
    units = int(match.group()) if match else None
    return units if units and 1 <= units <= MAX_UNITS else None


def valid_mobile(value) -> Optional[str]:
    phone = bs.normalize_phone(value)
    return phone if phone and re.fullmatch(r"[6-9]\d{9}", phone) else None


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
            logger.warning("Twilio send failed with status %s", response.status_code)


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
# Saved state
# ---------------------------------------------------------------------------

class BotStore:
    """Conversations, donors and requests waiting for a volunteer, kept in one JSON file."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.lock = threading.RLock()
        self._sender_locks: dict[str, threading.Lock] = {}
        self.data = {"conversations": {}, "donors": {}, "pending": {}, "approved": {}, "next_ref": 1}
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
    on_saved: Callable[[str], None] = lambda req_id: None  # (request id) alert in-app donors and the NGO
    volunteers: tuple[str, ...] = ()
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
        for key in ("draft", "field", "pending_input", "conflict", "needs_review"):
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
        choice = {"1": "en", "english": "en", "2": "hi", "हिंदी": "hi", "hindi": "hi",
                  "3": "te", "తెలుగు": "te", "telugu": "te"}.get(word(text))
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
        conv["role"] = role
        if conv.get("location"):
            self._after_location(sender, conv)
        else:
            self._go(conv, "location")
            self._say(sender, conv, "ask_location")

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

        conv["draft"] = draft
        self._confirm_or_continue(sender, conv)

    def _summary(self, conv: dict) -> str:
        labels = SUMMARY_LABELS[conv["lang"]]
        draft = conv["draft"]
        return "\n".join(
            f"- {labels[name]}: {draft[name]}" for name in REQUIRED_FIELDS if draft.get(name) is not None
        )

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
            value = bs.normalize_blood_group(text)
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
        listed = "yes" if self._find_hospitals(fields, exact_only=True) else "NO, check it first"
        self._notify_volunteers(
            f"🩸 New blood request {ref}\n"
            f"{fields.blood_group_required}, {fields.units_required} unit(s)\n"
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
        for key in ("draft", "field", "conflict", "needs_review"):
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
        if choice == "1":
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
