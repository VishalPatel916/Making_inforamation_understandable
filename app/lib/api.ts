const API_URL =
  process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000";

// ---------------------------------------------------------------------------
// Text extraction
// ---------------------------------------------------------------------------

export interface ExtractTextResponse {
  filename: string;
  status: "success" | "no_text_found";
  characters: number;
  text: string;
  method: string;
  message: string;
}

export async function extractDocumentText(
  file: File
): Promise<ExtractTextResponse> {
  const formData = new FormData();

  formData.append("file", file);

  const response = await fetch(`${API_URL}/api/extract-text`, {
    method: "POST",
    body: formData,
  });

  const data = await response.json();

  if (!response.ok) {
    throw new Error(
      typeof data.detail === "string"
        ? data.detail
        : "Unable to process the uploaded document."
    );
  }

  return data as ExtractTextResponse;
}

// ---------------------------------------------------------------------------
// Explain (Flow 1)
// ---------------------------------------------------------------------------

export interface ExplainResponse {
  status: "success";
  explanation: string;
  model: string;
  session_id: string;
}

export async function explainInformation(
  text: string,
  language: string = "en",
): Promise<ExplainResponse> {
  if (!text.trim()) {
    throw new Error("Please enter or upload some text to explain.");
  }

  const response = await fetch(`${API_URL}/api/explain`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ text, language }),
  });

  const data = await response.json();

  if (!response.ok) {
    throw new Error(
      data.detail || "Unable to explain this information. Please try again.",
    );
  }

  return data as ExplainResponse;
}

// ---------------------------------------------------------------------------
// Follow-up chat (FR-17 to FR-21)
// ---------------------------------------------------------------------------

// A platform source the answer cites as [n] (FR-27d); one source can cover several passage numbers.
export interface Source {
  ids: number[];
  title: string;
  source_name: string;
  url: string;
  page: number | null;
}

export interface ChatResponse {
  status: "success";
  answer: string;
  model: string;
  session_id: string;
  sources?: Source[];
}

export async function sendChatMessage(
  sessionId: string,
  message: string,
  language: string = "en",
): Promise<ChatResponse> {
  const response = await fetch(`${API_URL}/api/chat`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      session_id: sessionId,
      message,
      language,
    }),
  });

  const data = await response.json();

  if (!response.ok) {
    throw new Error(
      data.detail || "Unable to get an answer. Please try again.",
    );
  }

  return data as ChatResponse;
}

// ---------------------------------------------------------------------------
// Platform ask (FR-22 to FR-27l)
// ---------------------------------------------------------------------------

export interface PlatformAskResponse {
  status: "success";
  answer: string;
  model: string;
  session_id: string;
  has_document: boolean;
  role: string;
  topic: string;
  sources: Source[];
}

export async function platformAsk(
  role: string,
  topic: string,
  question: string,
  documentText: string = "",
  language: string = "en",
): Promise<PlatformAskResponse> {
  const response = await fetch(`${API_URL}/api/platform-ask`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      role,
      topic,
      question,
      document_text: documentText,
      language,
    }),
  });

  const data = await response.json();

  if (!response.ok) {
    throw new Error(
      data.detail || "Unable to answer your question. Please try again.",
    );
  }

  return data as PlatformAskResponse;
}

// ---------------------------------------------------------------------------
// Contact information (FR-27m)
// ---------------------------------------------------------------------------

export interface ContactInfo {
  name: string;
  email: string;
  phone: string;
  website: string;
  description: string;
}

export async function getContactInfo(): Promise<ContactInfo> {
  const response = await fetch(`${API_URL}/api/contact`);
  const data = await response.json();

  if (!response.ok) {
    throw new Error("Unable to load contact information.");
  }

  return data as ContactInfo;
}

// ---------------------------------------------------------------------------
// Session cleanup (FR-27i)
// ---------------------------------------------------------------------------

export async function deleteSession(sessionId: string): Promise<void> {
  try {
    // keepalive lets the request finish while the page is being closed.
    await fetch(`${API_URL}/api/session/${encodeURIComponent(sessionId)}`, {
      method: "DELETE",
      keepalive: true,
    });
  } catch {
    // The backend also expires inactive sessions, so a failed delete is safe.
  }
}

// ---------------------------------------------------------------------------
// Blood Requests & Action Cards (Hackathon 1 Deliverable)
// ---------------------------------------------------------------------------

export interface BloodRequestFields {
  patient_first_name?: string | null;
  patient_last_name?: string | null;
  age?: number | null;
  gender?: string | null;
  blood_group_required?: string | null;
  component_required?: string | null;
  units_required?: number | null;
  urgency_level?: string | null;
  diagnosis_reason?: string | null;
  hospital_name?: string | null;
  state?: string | null;
  city_district?: string | null;
  pincode?: string | null;
  attendant_name?: string | null;
  attendant_contact?: string | null;
  required_by_date?: string | null;
}

export interface ValidationReport {
  is_complete: boolean;
  status: "READY FOR BROADCAST" | "NEEDS VERIFICATION" | "INCOMPLETE";
  missing_fields: string[];
  ambiguous_fields: string[];
  follow_up_questions: string[];
  whatsapp_followup_message: string;
}

export interface ActionCard {
  request_id: string;
  language: string;
  status_badge: string;
  verification_disclaimer: string;
  card_markdown: string;
  whatsapp_broadcast_text: string;
  next_steps: string[];
}

export interface ProcessBloodRequestResponse {
  extracted_fields: BloodRequestFields;
  validation: ValidationReport;
  action_card: ActionCard;
  saved_to_csv: boolean;
  assigned_request_id?: string | null;
}

export interface PatientRecord {
  Request_ID: string;
  Patient_First_Name: string;
  Patient_Last_Name: string;
  Age: string;
  Gender: string;
  Blood_Group_Required: string;
  Component_Required: string;
  Units_Required: string;
  Urgency_Level: string;
  Diagnosis_Reason: string;
  Hospital_Name: string;
  State: string;
  City_District: string;
  Pincode: string;
  Attendant_Name: string;
  Attendant_Contact: string;
  Request_Date: string;
  Required_By_Date: string;
}

export async function fetchBloodRequests(filters?: {
  limit?: number;
  blood_group?: string;
  city?: string;
  urgency?: string;
}): Promise<{ count: number; requests: PatientRecord[] }> {
  const params = new URLSearchParams();
  if (filters?.limit) params.set("limit", filters.limit.toString());
  if (filters?.blood_group) params.set("blood_group", filters.blood_group);
  if (filters?.city) params.set("city", filters.city);
  if (filters?.urgency) params.set("urgency", filters.urgency);

  const res = await fetch(`${API_URL}/api/blood-requests/records?${params.toString()}`);
  if (!res.ok) throw new Error("Failed to load blood requests from database.");
  return res.json();
}

export async function processBloodRequestText(
  text: string,
  preferred_language: string = "en",
  auto_save_if_complete: boolean = false,
): Promise<ProcessBloodRequestResponse> {
  const res = await fetch(`${API_URL}/api/blood-requests/process-text`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      text,
      preferred_language,
      auto_save_if_complete,
    }),
  });
  const data = await res.json();
  if (!res.ok) throw new Error(data.detail || "Failed to process blood request.");
  return data;
}

export async function processBloodRequestFile(
  file: File,
  preferred_language: string = "en",
  auto_save_if_complete: boolean = false,
): Promise<ProcessBloodRequestResponse> {
  const formData = new FormData();
  formData.append("file", file);
  formData.append("preferred_language", preferred_language);
  formData.append("auto_save_if_complete", auto_save_if_complete ? "true" : "false");

  const res = await fetch(`${API_URL}/api/blood-requests/process-file`, {
    method: "POST",
    body: formData,
  });
  const data = await res.json();
  if (!res.ok) throw new Error(data.detail || "Failed to process blood request document.");
  return data;
}

export async function saveBloodRequest(fields: BloodRequestFields): Promise<{ status: string; request_id: string; message: string }> {
  const res = await fetch(`${API_URL}/api/blood-requests/save`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ fields }),
  });
  const data = await res.json();
  if (!res.ok) throw new Error(data.detail || "Failed to save request to database.");
  return data;
}

export async function generateActionCard(
  request_id?: string,
  fields?: BloodRequestFields,
  language: string = "en",
): Promise<ActionCard> {
  const res = await fetch(`${API_URL}/api/blood-requests/action-card`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ request_id, fields, language }),
  });
  const data = await res.json();
  if (!res.ok) throw new Error(data.detail || "Failed to generate action card.");
  return data;
}