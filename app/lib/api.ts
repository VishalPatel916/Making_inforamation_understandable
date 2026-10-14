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