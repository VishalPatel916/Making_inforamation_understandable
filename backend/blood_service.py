import csv
import json
import logging
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Optional, Literal
from pydantic import BaseModel, Field

from google import genai
from google.genai import types

logger = logging.getLogger("uvicorn.error")

# Same file (and BLOOD_REQUESTS_CSV override) that main.py serves to donors.
PATIENT_CSV = Path(
    os.getenv(
        "BLOOD_REQUESTS_CSV",
        Path(__file__).resolve().parent.parent / "patient_side.csv",
    )
)

# ---------------------------------------------------------------------------
# Pydantic Schemas
# ---------------------------------------------------------------------------

class BloodRequestFields(BaseModel):
    patient_first_name: Optional[str] = Field(None, description="Patient's first name if mentioned")
    patient_last_name: Optional[str] = Field(None, description="Patient's last name if mentioned")
    age: Optional[int] = Field(None, description="Age in years if mentioned")
    gender: Optional[str] = Field(None, description="Male, Female, or Other")
    blood_group_required: Optional[str] = Field(None, description="Standard blood group: A+, A-, B+, B-, AB+, AB-, O+, O-")
    component_required: Optional[str] = Field("Whole Blood", description="PRBC, Whole Blood, Platelets, SDP, FFP, etc.")
    units_required: Optional[int] = Field(None, description="Number of units required (integer)")
    urgency_level: Optional[str] = Field("High", description="Critical, High, or Normal")
    diagnosis_reason: Optional[str] = Field(None, description="Diagnosis, condition, or reason e.g. Thalassemia, Surgery, Dengue, Trauma")
    hospital_name: Optional[str] = Field(None, description="Hospital or clinic name")
    state: Optional[str] = Field(None, description="State in India")
    city_district: Optional[str] = Field(None, description="City or district")
    pincode: Optional[str] = Field(None, description="6-digit postal code")
    attendant_name: Optional[str] = Field(None, description="Contact person or attendant name")
    attendant_contact: Optional[str] = Field(None, description="10-digit mobile number or phone number")
    required_by_date: Optional[str] = Field(None, description="Date or deadline when blood is needed (YYYY-MM-DD or text like 'Immediate', 'Today')")

class ValidationReport(BaseModel):
    is_complete: bool
    status: Literal["READY FOR BROADCAST", "NEEDS VERIFICATION", "INCOMPLETE"]
    missing_fields: list[str]
    ambiguous_fields: list[str]
    follow_up_questions: list[str]
    whatsapp_followup_message: str

class ActionCard(BaseModel):
    request_id: str
    language: str
    status_badge: str
    verification_disclaimer: str
    card_markdown: str
    whatsapp_broadcast_text: str
    next_steps: list[str]

class ProcessBloodRequestResponse(BaseModel):
    extracted_fields: BloodRequestFields
    validation: ValidationReport
    action_card: ActionCard
    saved_to_csv: bool = False
    assigned_request_id: Optional[str] = None

# ---------------------------------------------------------------------------
# CSV Helper Functions
# ---------------------------------------------------------------------------

def get_next_request_id() -> str:
    """Generate sequential Request_ID like REQ-10101."""
    if not PATIENT_CSV.exists():
        return "REQ-10001"
    
    max_id = 10000
    try:
        with open(PATIENT_CSV, "r", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            for row in reader:
                req_id = row.get("Request_ID", "")
                match = re.search(r"REQ-(\d+)", req_id)
                if match:
                    max_id = max(max_id, int(match.group(1)))
    except Exception as e:
        logger.warning("Error reading max Request_ID: %s", e)
    
    return f"REQ-{max_id + 1}"

def read_all_patient_requests(limit: int = 100, blood_group: Optional[str] = None, city: Optional[str] = None, urgency: Optional[str] = None) -> list[dict]:
    """Read all patient requests from patient_side.csv with optional filters."""
    if not PATIENT_CSV.exists():
        return []
    
    results = []
    with open(PATIENT_CSV, "r", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        for row in reader:
            if blood_group and row.get("Blood_Group_Required", "").strip().upper() != blood_group.strip().upper():
                continue
            if city and city.lower() not in row.get("City_District", "").lower():
                continue
            if urgency and row.get("Urgency_Level", "").lower() != urgency.lower():
                continue
            results.append(row)
            if len(results) >= limit:
                break
    return results

def append_patient_request(req_id: str, fields: BloodRequestFields) -> bool:
    """Append a complete blood request into patient_side.csv."""
    fieldnames = [
        "Request_ID", "Patient_First_Name", "Patient_Last_Name", "Age", "Gender",
        "Blood_Group_Required", "Component_Required", "Units_Required", "Urgency_Level",
        "Diagnosis_Reason", "Hospital_Name", "State", "City_District", "Pincode",
        "Attendant_Name", "Attendant_Contact", "Request_Date", "Required_By_Date"
    ]
    
    today_str = datetime.now().strftime("%Y-%m-%d")
    
    row = {
        "Request_ID": req_id,
        "Patient_First_Name": fields.patient_first_name or "",
        "Patient_Last_Name": fields.patient_last_name or "",
        "Age": str(fields.age) if fields.age is not None else "",
        "Gender": fields.gender or "",
        "Blood_Group_Required": fields.blood_group_required or "",
        "Component_Required": fields.component_required or "Whole Blood",
        "Units_Required": str(fields.units_required) if fields.units_required is not None else "1",
        "Urgency_Level": fields.urgency_level or "High",
        "Diagnosis_Reason": fields.diagnosis_reason or "",
        "Hospital_Name": fields.hospital_name or "",
        "State": fields.state or "",
        "City_District": fields.city_district or "",
        "Pincode": fields.pincode or "",
        "Attendant_Name": fields.attendant_name or "",
        "Attendant_Contact": fields.attendant_contact or "",
        "Request_Date": today_str,
        "Required_By_Date": fields.required_by_date or today_str,
    }
    
    try:
        file_exists = PATIENT_CSV.exists() and PATIENT_CSV.stat().st_size > 0
        # Start on a fresh line if the file does not end with a newline.
        needs_newline = False
        if file_exists:
            with open(PATIENT_CSV, "rb") as f:
                f.seek(-1, os.SEEK_END)
                needs_newline = f.read(1) not in (b"\n", b"\r")
        with open(PATIENT_CSV, "a", encoding="utf-8", newline="") as f:
            if needs_newline:
                f.write("\n")
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            if not file_exists:
                writer.writeheader()
            writer.writerow(row)
        return True
    except Exception as e:
        logger.exception("Failed to write to patient_side.csv: %s", e)
        return False

# ---------------------------------------------------------------------------
# Gemini Extraction & Normalization
# ---------------------------------------------------------------------------

def parse_fallback_blood_fields(text: str) -> BloodRequestFields:
    """Heuristic regex-based extractor to handle WhatsApp forwards when LLM is unavailable."""
    fields = BloodRequestFields()
    
    # 1. Blood group regex: A+, B-, AB+, O pos, etc.
    bg_match = re.search(r'\b(A|B|AB|O)\s*(\+|\-|pos(?:itive)?|neg(?:ative)?|\+ve|\-ve)(?!\w)', text, re.IGNORECASE)
    if bg_match:
        group = bg_match.group(1).upper()
        sign_raw = bg_match.group(2).lower()
        sign = "-" if any(k in sign_raw for k in ["-", "neg"]) else "+"
        fields.blood_group_required = f"{group}{sign}"
    
    # 2. Units required: e.g. "2 units", "1 pkt", "3 bags"
    units_match = re.search(r'(\d+)\s*(?:units?|pkts?|packets?|bags?|bottles?)', text, re.IGNORECASE)
    if units_match:
        fields.units_required = int(units_match.group(1))
    elif "single donor" in text.lower() or "1 unit" in text.lower():
        fields.units_required = 1
        
    # 3. Component required: PRBC, Platelets, SDP, FFP, Whole Blood
    t_lower = text.lower()
    if "prbc" in t_lower or "packed red" in t_lower:
        fields.component_required = "PRBC"
    elif "sdp" in t_lower or "single donor platelet" in t_lower:
        fields.component_required = "SDP"
    elif "platelet" in t_lower:
        fields.component_required = "Platelets"
    elif "ffp" in t_lower or "plasma" in t_lower:
        fields.component_required = "FFP"
    elif "whole blood" in t_lower:
        fields.component_required = "Whole Blood"
        
    # 4. Indian 10-digit mobile number: +91 9876543210 or 9876543210
    phone_match = re.search(r'(?:\+91[\s\-]?)?([6-9]\d{9})\b', text)
    if phone_match:
        fields.attendant_contact = phone_match.group(1)
        
    # 5. Attendant name near contact or call keywords: e.g. "Call Suresh", "Attendant: Suresh"
    attendant_match = re.search(r'(?:call|contact|attendant|attender|dr\.?)\s*[:\-]?\s*([A-Za-z]+(?:\s+[A-Za-z]+)?)', text, re.IGNORECASE)
    if attendant_match:
        cand = attendant_match.group(1).strip()
        if cand.lower() not in ["urgent", "immediately", "hospital", "blood", "please", "sos", "dr"]:
            fields.attendant_name = cand
            
    # 6. Patient Name: e.g. "patient Ramesh", "Name: Suraj Patra"
    name_match = re.search(r'(?:patient(?:\s+name)?|name)\s*[:\-]?\s*([A-Za-z]+(?:\s+[A-Za-z]+)?)', text, re.IGNORECASE)
    if name_match:
        parts = name_match.group(1).strip().split()
        if len(parts) >= 1 and parts[0].lower() not in ["at", "in", "is", "for", "with"]:
            fields.patient_first_name = parts[0]
            if len(parts) >= 2 and parts[1].lower() not in ["at", "in", "is", "for"]:
                fields.patient_last_name = parts[1]
            
    # 7. Hospital name detection
    hosp_match = re.search(r'\b(?:at|in|hospital:?)\s+([A-Za-z0-9\s\.\&]{3,40}?(?:Hospital|Medical College|Clinic|Institute|Health Center))\b', text, re.IGNORECASE)
    if hosp_match:
        fields.hospital_name = hosp_match.group(1).strip()
    elif "apollo" in t_lower:
        fields.hospital_name = "Apollo Hospital"
    elif "aiims" in t_lower:
        fields.hospital_name = "AIIMS"
    elif "nims" in t_lower:
        fields.hospital_name = "NIMS"
    elif "mch" in t_lower or "medical college" in t_lower:
        fields.hospital_name = "Medical College & Hospital"
        
    # 8. City detection (common Indian cities)
    cities = ["Hyderabad", "Kolkata", "Delhi", "Bengaluru", "Bangalore", "Mumbai", "Chennai", "Pune", "Secunderabad", "Ahmedabad", "Jaipur", "Lucknow", "Visakhapatnam", "Vijayawada"]
    for city in cities:
        if city.lower() in t_lower:
            fields.city_district = city
            break
            
    # 9. Diagnosis / Reason
    reasons = ["Thalassemia", "Sickle-beta thalassemia", "Sickle cell", "Dengue", "Surgery", "Accident", "Trauma", "Anemia", "Cancer", "Leukemia"]
    for r in reasons:
        if r.lower() in t_lower:
            fields.diagnosis_reason = r
            break
            
    # 10. Urgency
    if any(k in t_lower for k in ["urgent", "emergency", "critical", "sos", "immediately"]):
        fields.urgency_level = "Critical"
    else:
        fields.urgency_level = "High"
        
    # 11. Required by date
    if "today" in t_lower or "immediate" in t_lower or "sos" in t_lower:
        fields.required_by_date = datetime.now().strftime("%Y-%m-%d")
    elif "tomorrow" in t_lower:
        fields.required_by_date = "Tomorrow"
        
    return fields


def extract_blood_request_from_text(text: str, client: genai.Client, models: list[str]) -> BloodRequestFields:
    """Use Gemini with structured output to extract fields from freeform/OCR text, with regex fallback."""
    prompt = (
        "You are an expert medical triage assistant for the NGO Blood Warriors.\n"
        "Your task is to extract structured blood request details from the following informal message, "
        "medical prescription, hospital requisition slip, or WhatsApp forward.\n\n"
        "Rules:\n"
        "1. Identify blood group accurately (A+, A-, B+, B-, AB+, AB-, O+, O-). Recognize variations like "
        "'B pos', 'B+ve', 'O negative', 'AB -ve'.\n"
        "2. Extract units required as an integer. Recognize abbreviations like '2 pkts', '1 unit PRBC', 'SDP'.\n"
        "3. Extract hospital name, city, state, or landmark.\n"
        "4. Extract attendant name and phone/mobile contact number (typically a 10-digit Indian number).\n"
        "5. Recognize transliterated Hindi ('khoon chahiye', 'zaroori') and Telugu ('raktham avasaram').\n"
        "6. If a field is not present or completely unclear, set it to null. DO NOT guess or invent numbers or blood groups.\n\n"
        f"INPUT TEXT:\n\"\"\"{text}\"\"\""
    )
    
    # Free-tier quota is per model, so try every model before the regex fallback.
    for candidate_model in models:
        try:
            response = client.models.generate_content(
                model=candidate_model,
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=BloodRequestFields,
                ),
            )
            data = json.loads(response.text)
            extracted = BloodRequestFields(**data)
            # If Gemini returned empty fields for obvious patterns, complement with fallback
            if not extracted.blood_group_required or not extracted.attendant_contact:
                fallback = parse_fallback_blood_fields(text)
                if not extracted.blood_group_required:
                    extracted.blood_group_required = fallback.blood_group_required
                if not extracted.attendant_contact:
                    extracted.attendant_contact = fallback.attendant_contact
                if not extracted.hospital_name:
                    extracted.hospital_name = fallback.hospital_name
                if not extracted.units_required:
                    extracted.units_required = fallback.units_required
                if not extracted.required_by_date:
                    extracted.required_by_date = fallback.required_by_date
            return extracted
        except Exception as e:
            logger.warning("Gemini extraction with %s failed: %s", candidate_model, str(e)[:200])

    logger.warning("All Gemini extraction attempts failed. Using fallback heuristic parser.")
    return parse_fallback_blood_fields(text)

# ---------------------------------------------------------------------------
# Validation & Follow-up Generation
# ---------------------------------------------------------------------------

REQUIRED_CORE_FIELDS = [
    ("blood_group_required", "Blood Group (e.g., A+, O-, B+)"),
    ("units_required", "Number of Units required"),
    ("hospital_name", "Hospital Name and City"),
    ("attendant_contact", "Attendant Contact Phone Number"),
    ("required_by_date", "Date or Urgency needed (e.g. Immediately, Today)"),
]

def validate_blood_request(fields: BloodRequestFields, preferred_lang: str = "en") -> ValidationReport:
    """Detect missing or ambiguous fields and formulate focused follow-up questions."""
    missing = []
    follow_ups = []
    
    if not fields.blood_group_required:
        missing.append("Blood Group")
        if preferred_lang == "hi":
            follow_ups.append("मरीज को किस ब्लड ग्रुप (Blood Group) की जरूरत है?")
        elif preferred_lang == "te":
            follow_ups.append("రోగికి ఏ బ్లడ్ గ్రూప్ (Blood Group) రక్తం అవసరం?")
        else:
            follow_ups.append("Which blood group is required for the patient?")

    if not fields.units_required or fields.units_required <= 0:
        missing.append("Units Required")
        if preferred_lang == "hi":
            follow_ups.append("रक्त या प्लेटलेट्स के कितने यूनिट (Units) चाहिए?")
        elif preferred_lang == "te":
            follow_ups.append("ఎన్ని యూనిట్ల (Units) రక్తం లేదా ప్లేట్‌లెట్స్ అవసరం?")
        else:
            follow_ups.append("How many units of blood or platelets are needed?")

    if not fields.hospital_name:
        missing.append("Hospital / Location")
        if preferred_lang == "hi":
            follow_ups.append("मरीज किस अस्पताल (Hospital) और शहर में भर्ती है?")
        elif preferred_lang == "te":
            follow_ups.append("రోగి ఏ ఆసుపత్రి (Hospital) మరియు నగరంలో ఉన్నారు?")
        else:
            follow_ups.append("Which hospital and city is the patient admitted in?")

    if not fields.attendant_contact:
        missing.append("Contact Details")
        if preferred_lang == "hi":
            follow_ups.append("कृपया अटेंडेंट का संपर्क नंबर (Mobile Number) प्रदान करें।")
        elif preferred_lang == "te":
            follow_ups.append("దయచేసి సంప్రదించవలసిన ఫోన్ నంబర్ (Mobile Number) తెలియజేయండి.")
        else:
            follow_ups.append("Please provide the contact phone number for the patient's attendant.")

    if not fields.required_by_date:
        missing.append("Required Date / Urgency")
        if preferred_lang == "hi":
            follow_ups.append("रक्त कब तक चाहिए (तुरंत / आज / किस तारीख को)?")
        elif preferred_lang == "te":
            follow_ups.append("రక్తం ఎప్పటిలోగా అవసరం (వెంటనే / ఈరోజు / ఏ తేదీన)?")
        else:
            follow_ups.append("By when is the blood required (Immediately / Today / Specific date)?")

    # Ambiguity checks
    ambiguous = []
    if fields.blood_group_required and fields.blood_group_required.upper() not in ["A+", "A-", "B+", "B-", "AB+", "AB-", "O+", "O-"]:
        ambiguous.append(f"Uncertain blood group format: '{fields.blood_group_required}'")

    if not missing and not ambiguous:
        status = "READY FOR BROADCAST"
    elif len(missing) <= 2 and fields.blood_group_required:
        status = "NEEDS VERIFICATION"
    else:
        status = "INCOMPLETE"

    # Formulate unified WhatsApp follow-up prompt
    if follow_ups:
        if preferred_lang == "hi":
            whatsapp_msg = (
                "🙏 नमस्ते, ब्लड वॉरियर्स (Blood Warriors) में आपका अनुरोध प्राप्त हुआ। "
                "अनुरोध को पूरा करने के लिए कृपया निम्नलिखित विवरण साझा करें:\n\n" +
                "\n".join([f"• {q}" for q in follow_ups]) +
                "\n\nधन्यवाद।"
            )
        elif preferred_lang == "te":
            whatsapp_msg = (
                "🙏 నమస్కారం, బ్లడ్ వారియర్స్ (Blood Warriors) కు మీ అభ్యర్థన అందింది. "
                "రక్తదాతలను సమకూర్చడానికి దయచేసి క్రింది వివరాలు తెలపండి:\n\n" +
                "\n".join([f"• {q}" for q in follow_ups]) +
                "\n\nధన్యవాదాలు."
            )
        else:
            whatsapp_msg = (
                "🙏 Hello, Blood Warriors has received your blood request. "
                "To help coordinate donors immediately, please provide the following missing details:\n\n" +
                "\n".join([f"• {q}" for q in follow_ups]) +
                "\n\nThank you for helping us verify this urgent request."
            )
    else:
        whatsapp_msg = "All required details have been received. Thank you!"

    return ValidationReport(
        is_complete=(len(missing) == 0),
        status=status,
        missing_fields=missing,
        ambiguous_fields=ambiguous,
        follow_up_questions=follow_ups,
        whatsapp_followup_message=whatsapp_msg,
    )

# ---------------------------------------------------------------------------
# Multilingual Action-Card Generator
# ---------------------------------------------------------------------------

def generate_action_card(req_id: str, fields: BloodRequestFields, validation: ValidationReport, language: str = "en") -> ActionCard:
    """Generate a structured, localized action card for donors and NGO volunteers."""
    bg = fields.blood_group_required or "Unknown"
    units = f"{fields.units_required} Unit(s)" if fields.units_required else "Units Not Specified"
    comp = fields.component_required or "Blood"
    hosp = fields.hospital_name or "Hospital Not Specified"
    city = f", {fields.city_district}" if fields.city_district else ""
    state = f", {fields.state}" if fields.state else ""
    location = f"{hosp}{city}{state}"
    contact = fields.attendant_contact or "Contact Pending"
    attendant = f" ({fields.attendant_name})" if fields.attendant_name else ""
    urgency = fields.urgency_level or "Urgent"
    diag = fields.diagnosis_reason or "Medical Requirement"
    req_date = fields.required_by_date or "Immediate"
    patient_name = f"{fields.patient_first_name or ''} {fields.patient_last_name or ''}".strip() or "Patient"

    # Status Badges
    status_badge = validation.status

    if language == "hi":
        disclaimer = "⚠️ सुरक्षा सूचना: यह विवरण अनुरोध संदेश से निकाला गया है। रक्तदान से पहले रक्त बैंक और अस्पताल से स्वतंत्र सत्यापन अनिवार्य है।"
        broadcast_text = (
            f"🩸 *रक्तदान अनुरोध (BLOOD REQUEST)* 🩸\n"
            f"━━━━━━━━━━━━━━━━━━━\n"
            f"🆔 *अनुरोध संख्या:* {req_id}\n"
            f"🩸 *रक्त समूह:* *{bg}* ({units} - {comp})\n"
            f"🏥 *अस्पताल:* {location}\n"
            f"👤 *मरीज:* {patient_name} ({diag})\n"
            f"⚡ *आपातकालीन स्थिति:* {urgency}\n"
            f"📅 *कब तक चाहिए:* {req_date}\n"
            f"📞 *संपर्क:* {contact}{attendant}\n"
            f"━━━━━━━━━━━━━━━━━━━\n"
            f"स्थिति: {status_badge}\n"
            f"कृप्या इच्छुक रक्तदाता तुरंत संपर्क करें। शेयर करें और जीवन बचाएं! 🙏\n"
            f"— ब्लड वॉरियर्स (Blood Warriors NGO)"
        )
        next_steps = [
            f"रक्तदाता अटेंडेंट ({contact}) से संपर्क करें।",
            f"अस्पताल के रक्त बैंक ({hosp}) में सीधे दान करें।",
            "रक्तदान करने से पहले कम से कम 3 महीने का अंतराल और अच्छा स्वास्थ्य सुनिश्चित करें।"
        ]
        card_md = (
            f"### 🩸 रक्त अनुरोध कार्ड: {bg} ({status_badge})\n\n"
            f"**अनुरोध संख्या:** `{req_id}`\n\n"
            f"- **रक्त समूह:** **{bg}** ({units} {comp})\n"
            f"- **अस्पताल:** {location}\n"
            f"- **मरीज:** {patient_name} ({diag})\n"
            f"- **आवश्यकता तिथि:** {req_date} (स्थिति: {urgency})\n"
            f"- **संपर्क व्यक्ति:** {contact}{attendant}\n\n"
            f"> {disclaimer}"
        )
    elif language == "te":
        disclaimer = "⚠️ భద్రతా హెచ్చరిక: ఈ వివరాలు సందేశం నుండి సేకరించబడ్డాయి. రక్తదానానికి ముందు ఆసుపత్రి మరియు బ్లడ్ బ్యాంకు ద్వారా ధృవీకరణ అవసరం."
        broadcast_text = (
            f"🩸 *రక్త అవసరాల అభ్యర్థన (BLOOD REQUEST)* 🩸\n"
            f"━━━━━━━━━━━━━━━━━━━\n"
            f"🆔 *అభ్యర్థన ID:* {req_id}\n"
            f"🩸 *బ్లడ్ గ్రూప్:* *{bg}* ({units} - {comp})\n"
            f"🏥 *ఆసుపత్రి:* {location}\n"
            f"👤 *రోగి:* {patient_name} ({diag})\n"
            f"⚡ *అత్యవసరం:* {urgency}\n"
            f"📅 *తేదీ:* {req_date}\n"
            f"📞 *సంప్రదించండి:* {contact}{attendant}\n"
            f"━━━━━━━━━━━━━━━━━━━\n"
            f"స్థితి: {status_badge}\n"
            f"రక్తదానం చేయడానికి ముందుకు రండి. ఒకరి ప్రాణాన్ని కాపాడండి! 🙏\n"
            f"— బ్లడ్ వారియర్స్ (Blood Warriors NGO)"
        )
        next_steps = [
            f"అటెండెంట్‌ను సంప్రదించండి: {contact}",
            f"{hosp} బ్లడ్ బ్యాంకు వద్దకు చేరుకోండి.",
            "రక్తదాతలు 18-65 సంవత్సరాల మధ్య వయస్సు మరియు 45 కిలోల బరువు కలిగి ఉండాలి."
        ]
        card_md = (
            f"### 🩸 బ్లడ్ రిక్వెస్ట్ యాక్షన్ కార్డ్: {bg} ({status_badge})\n\n"
            f"**రిక్వెస్ట్ ID:** `{req_id}`\n\n"
            f"- **బ్లడ్ గ్రూప్:** **{bg}** ({units} {comp})\n"
            f"- **ఆసుపత్రి:** {location}\n"
            f"- **రోగి:** {patient_name} ({diag})\n"
            f"- **అవసరమైన సమయం:** {req_date} ({urgency})\n"
            f"- **సంప్రదించవలసిన ఫోన్:** {contact}{attendant}\n\n"
            f"> {disclaimer}"
        )
    else:
        disclaimer = "⚠️ SAFETY NOTICE: Extracted from user message. Independent hospital verification required before confirming blood issuance."
        broadcast_text = (
            f"🩸 *URGENT BLOOD REQUIREMENT* 🩸\n"
            f"━━━━━━━━━━━━━━━━━━━\n"
            f"🆔 *Request ID:* {req_id}\n"
            f"🩸 *Blood Group:* *{bg}* ({units} - {comp})\n"
            f"🏥 *Hospital:* {location}\n"
            f"👤 *Patient:* {patient_name} ({diag})\n"
            f"⚡ *Urgency:* {urgency}\n"
            f"📅 *Needed By:* {req_date}\n"
            f"📞 *Contact Attendant:* {contact}{attendant}\n"
            f"━━━━━━━━━━━━━━━━━━━\n"
            f"Status: {status_badge}\n"
            f"Eligible donors, please step forward to donate. Every unit saves a life! 🙏\n"
            f"— Blood Warriors NGO"
        )
        next_steps = [
            f"Call attendant directly at {contact} to confirm current requirement.",
            f"Visit blood bank at {hosp}.",
            "Verify donor criteria: 18-65 yrs, >= 45 kg, Hb >= 12.5 g/dL, no recent illnesses."
        ]
        card_md = (
            f"### 🩸 Blood Request Action Card: {bg} ({status_badge})\n\n"
            f"**Request ID:** `{req_id}`\n\n"
            f"- **Blood Group:** **{bg}** ({units} {comp})\n"
            f"- **Hospital & Location:** {location}\n"
            f"- **Patient / Reason:** {patient_name} ({diag})\n"
            f"- **Urgency / Deadline:** {req_date} ({urgency})\n"
            f"- **Attendant Contact:** {contact}{attendant}\n\n"
            f"> {disclaimer}"
        )

    return ActionCard(
        request_id=req_id,
        language=language,
        status_badge=status_badge,
        verification_disclaimer=disclaimer,
        card_markdown=card_md,
        whatsapp_broadcast_text=broadcast_text,
        next_steps=next_steps,
    )
