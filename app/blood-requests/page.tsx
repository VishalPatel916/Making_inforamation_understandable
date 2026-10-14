"use client";

import { useEffect, useState, useRef } from "react";
import SiteHeader from "../components/SiteHeader";
import { useLanguage } from "../components/LanguageProvider";
import {
  fetchBloodRequests,
  processBloodRequestText,
  processBloodRequestFile,
  generateActionCard,
  saveBloodRequest,
  type PatientRecord,
  type ProcessBloodRequestResponse,
  type ActionCard,
} from "../lib/api";

const BLOOD_GROUPS = ["All", "A+", "A-", "B+", "B-", "AB+", "AB-", "O+", "O-"];
const URGENCIES = ["All", "Critical", "High", "Normal"];

export default function BloodRequestsPage() {
  const { language } = useLanguage();

  const [activeTab, setActiveTab] = useState<"triage" | "database">("triage");
  
  // Triage state
  const [inputText, setInputText] = useState("");
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [cardLang, setCardLang] = useState<"en" | "hi" | "te">("en");
  const [isProcessing, setIsProcessing] = useState(false);
  const [triageError, setTriageError] = useState("");
  const [triageResult, setTriageResult] = useState<ProcessBloodRequestResponse | null>(null);
  const [copiedFollowup, setCopiedFollowup] = useState(false);
  const [copiedBroadcast, setCopiedBroadcast] = useState(false);
  const [saveSuccessMsg, setSaveSuccessMsg] = useState("");
  const [isSaving, setIsSaving] = useState(false);

  // Database state
  const [records, setRecords] = useState<PatientRecord[]>([]);
  const [isLoadingDb, setIsLoadingDb] = useState(false);
  const [selectedBg, setSelectedBg] = useState("All");
  const [selectedUrgency, setSelectedUrgency] = useState("All");
  const [searchCity, setSearchCity] = useState("");
  const [selectedRecord, setSelectedRecord] = useState<PatientRecord | null>(null);
  const [dbActionCard, setDbActionCard] = useState<ActionCard | null>(null);
  const [isGeneratingDbCard, setIsGeneratingDbCard] = useState(false);

  const fileInputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (activeTab === "database") {
      loadDatabaseRecords();
    }
  }, [activeTab, selectedBg, selectedUrgency, searchCity]);

  async function loadDatabaseRecords() {
    setIsLoadingDb(true);
    try {
      const data = await fetchBloodRequests({
        limit: 100,
        blood_group: selectedBg !== "All" ? selectedBg : undefined,
        urgency: selectedUrgency !== "All" ? selectedUrgency : undefined,
        city: searchCity.trim() || undefined,
      });
      setRecords(data.requests);
    } catch (e: any) {
      console.error(e);
    } finally {
      setIsLoadingDb(false);
    }
  }

  async function handleTriageSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!inputText.trim() && !selectedFile) {
      setTriageError("Please paste an informal message or upload a prescription slip/screenshot.");
      return;
    }

    setTriageError("");
    setSaveSuccessMsg("");
    setIsProcessing(true);
    setTriageResult(null);

    try {
      let res: ProcessBloodRequestResponse;
      if (selectedFile) {
        res = await processBloodRequestFile(selectedFile, cardLang, false);
      } else {
        res = await processBloodRequestText(inputText, cardLang, false);
      }
      setTriageResult(res);
    } catch (err: any) {
      setTriageError(err.message || "Failed to process request. Please try again.");
    } finally {
      setIsProcessing(false);
    }
  }

  async function handleSaveToDatabase() {
    if (!triageResult?.extracted_fields) return;
    setIsSaving(true);
    setSaveSuccessMsg("");
    try {
      const res = await saveBloodRequest(triageResult.extracted_fields);
      setSaveSuccessMsg(`Saved successfully to patient_side.csv as ${res.request_id}!`);
      // Update local action card with the real ID
      setTriageResult({
        ...triageResult,
        saved_to_csv: true,
        assigned_request_id: res.request_id,
        action_card: {
          ...triageResult.action_card,
          request_id: res.request_id,
        },
      });
    } catch (e: any) {
      setTriageError(e.message || "Failed to save to database.");
    } finally {
      setIsSaving(false);
    }
  }

  async function handleViewRecordCard(record: PatientRecord) {
    setSelectedRecord(record);
    setIsGeneratingDbCard(true);
    try {
      const card = await generateActionCard(record.Request_ID, undefined, cardLang);
      setDbActionCard(card);
    } catch (e) {
      console.error(e);
    } finally {
      setIsGeneratingDbCard(false);
    }
  }

  function copyText(text: string, type: "followup" | "broadcast") {
    navigator.clipboard.writeText(text);
    if (type === "followup") {
      setCopiedFollowup(true);
      setTimeout(() => setCopiedFollowup(false), 2500);
    } else {
      setCopiedBroadcast(true);
      setTimeout(() => setCopiedBroadcast(false), 2500);
    }
  }

  return (
    <div className="min-h-screen bg-[#f8fafc] text-slate-800 flex flex-col">
      <SiteHeader />

      <main className="flex-1 max-w-6xl w-full mx-auto px-4 py-8 sm:px-6">
        {/* Page Header */}
        <div className="mb-8 text-center sm:text-left flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4 border-b border-slate-200 pb-6">
          <div>
            <div className="inline-flex items-center gap-2 rounded-full border border-red-100 bg-red-50 px-3 py-1 text-xs font-semibold text-red-700 mb-2">
              <span className="h-2 w-2 rounded-full bg-red-600 animate-pulse" />
              Blood Warriors Core Pipeline (Hackathon 1)
            </div>
            <h1 className="text-3xl font-extrabold text-slate-900 tracking-tight">
              Blood Request Triage & Action Cards
            </h1>
            <p className="mt-1 text-slate-600 text-sm max-w-2xl">
              Turn unstructured WhatsApp messages, prescriptions, and social posts into structured records, 
              generate follow-up questions, and produce multilingual donor broadcast cards.
            </p>
          </div>

          {/* Tab Switcher */}
          <div className="flex bg-slate-200 p-1 rounded-xl self-center sm:self-auto">
            <button
              onClick={() => setActiveTab("triage")}
              className={`px-4 py-2 text-sm font-semibold rounded-lg transition ${
                activeTab === "triage"
                  ? "bg-white text-slate-900 shadow-sm"
                  : "text-slate-600 hover:text-slate-900"
              }`}
            >
              📥 Triage New Request
            </button>
            <button
              onClick={() => setActiveTab("database")}
              className={`px-4 py-2 text-sm font-semibold rounded-lg transition ${
                activeTab === "database"
                  ? "bg-white text-slate-900 shadow-sm"
                  : "text-slate-600 hover:text-slate-900"
              }`}
            >
              📊 Database ({records.length || "100"} Records)
            </button>
          </div>
        </div>

        {/* TAB 1: TRIAGE NEW REQUEST */}
        {activeTab === "triage" && (
          <div className="space-y-8">
            {/* Input Form Card */}
            <div className="bg-white border border-slate-200 rounded-2xl p-6 shadow-sm">
              <form onSubmit={handleTriageSubmit} className="space-y-5">
                <div>
                  <label className="block text-sm font-bold text-slate-900 mb-1">
                    Paste Informal Message (WhatsApp / SMS / Social Post):
                  </label>
                  <textarea
                    rows={4}
                    value={inputText}
                    onChange={(e) => setInputText(e.target.value)}
                    placeholder="e.g. Urgent! 2 units B+ve blood needed for 8yo thalassemia child at Rainbow Hospital Hyderabad. Req date: Today. Contact: 9876543210 (Ramesh)"
                    className="w-full rounded-xl border border-slate-300 p-3 text-sm focus:border-red-500 focus:outline-none focus:ring-2 focus:ring-red-200"
                  />
                </div>

                {/* File Upload Section */}
                <div>
                  <label className="block text-sm font-bold text-slate-900 mb-1">
                    Or Upload Doctor Prescription / Hospital Requisition Slip / Screenshot:
                  </label>
                  <div className="flex items-center gap-3">
                    <input
                      type="file"
                      ref={fileInputRef}
                      accept=".jpg,.jpeg,.png,.pdf,.docx,.txt"
                      onChange={(e) => setSelectedFile(e.target.files?.[0] || null)}
                      className="text-sm file:mr-4 file:py-2 file:px-4 file:rounded-xl file:border-0 file:text-sm file:font-semibold file:bg-slate-100 file:text-slate-700 hover:file:bg-slate-200 cursor-pointer"
                    />
                    {selectedFile && (
                      <button
                        type="button"
                        onClick={() => {
                          setSelectedFile(null);
                          if (fileInputRef.current) fileInputRef.current.value = "";
                        }}
                        className="text-xs text-red-600 hover:underline"
                      >
                        Remove file
                      </button>
                    )}
                  </div>
                  <p className="text-xs text-slate-500 mt-1">
                    ✨ Multimodal OCR enabled: Reads cursive doctor handwriting, OPD cards, and mixed scripts (English, Hindi, Telugu).
                  </p>
                </div>

                {/* Language Picker & Submit */}
                <div className="flex flex-wrap items-center justify-between gap-4 pt-3 border-t border-slate-100">
                  <div className="flex items-center gap-2">
                    <span className="text-sm font-semibold text-slate-700">Action Card Language:</span>
                    <select
                      value={cardLang}
                      onChange={(e) => setCardLang(e.target.value as any)}
                      className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm font-medium text-slate-800 focus:border-red-500 focus:outline-none"
                    >
                      <option value="en">English</option>
                      <option value="hi">हिंदी (Hindi)</option>
                      <option value="te">తెలుగు (Telugu)</option>
                    </select>
                  </div>

                  <button
                    type="submit"
                    disabled={isProcessing}
                    className="flex items-center gap-2 rounded-xl bg-red-600 px-6 py-2.5 text-sm font-bold text-white shadow hover:bg-red-700 transition disabled:opacity-50"
                  >
                    {isProcessing ? (
                      <>
                        <span className="h-4 w-4 rounded-full border-2 border-white border-t-transparent animate-spin" />
                        Analyzing with Gemini...
                      </>
                    ) : (
                      "🚀 Analyze & Generate Action Card"
                    )}
                  </button>
                </div>

                {triageError && (
                  <div className="rounded-xl border border-red-200 bg-red-50 p-3 text-sm text-red-700">
                    {triageError}
                  </div>
                )}
              </form>
            </div>

            {/* Triage Results Display */}
            {triageResult && (
              <div className="space-y-6 animate-fadeIn">
                {/* Status Bar */}
                <div className={`p-4 rounded-2xl border flex flex-wrap items-center justify-between gap-4 ${
                  triageResult.validation.status === "READY FOR BROADCAST"
                    ? "bg-emerald-50 border-emerald-200 text-emerald-900"
                    : triageResult.validation.status === "NEEDS VERIFICATION"
                    ? "bg-amber-50 border-amber-200 text-amber-900"
                    : "bg-red-50 border-red-200 text-red-900"
                }`}>
                  <div className="flex items-center gap-3">
                    <span className="text-2xl">
                      {triageResult.validation.status === "READY FOR BROADCAST" ? "✅" : triageResult.validation.status === "NEEDS VERIFICATION" ? "⚠️" : "❌"}
                    </span>
                    <div>
                      <h3 className="font-extrabold text-base tracking-wide">
                        STATUS: {triageResult.validation.status}
                      </h3>
                      <p className="text-xs opacity-90">
                        {triageResult.validation.is_complete
                          ? "All required fields are present. Ready for donor broadcast."
                          : "Some required details are missing or need clarification before broadcasting."}
                      </p>
                    </div>
                  </div>

                  {/* Save to DB button */}
                  <div className="flex items-center gap-3">
                    {saveSuccessMsg ? (
                      <span className="text-sm font-semibold text-emerald-700">{saveSuccessMsg}</span>
                    ) : (
                      <button
                        onClick={handleSaveToDatabase}
                        disabled={isSaving}
                        className="rounded-xl bg-slate-900 text-white px-4 py-2 text-xs font-bold hover:bg-slate-800 transition disabled:opacity-50"
                      >
                        {isSaving ? "Saving..." : "💾 Save to patient_side.csv"}
                      </button>
                    )}
                  </div>
                </div>

                {/* Missing Information / WhatsApp Follow-up Banner */}
                {triageResult.validation.missing_fields.length > 0 && (
                  <div className="rounded-2xl border border-amber-300 bg-amber-50/80 p-5 shadow-sm space-y-3">
                    <div className="flex items-center justify-between">
                      <h4 className="font-bold text-amber-900 text-sm flex items-center gap-2">
                        <span>💬</span> WhatsApp Follow-up Questions for Bot:
                      </h4>
                      <button
                        onClick={() => copyText(triageResult.validation.whatsapp_followup_message, "followup")}
                        className="px-3 py-1 bg-amber-200 text-amber-900 rounded-lg text-xs font-bold hover:bg-amber-300 transition"
                      >
                        {copiedFollowup ? "✓ Copied to Clipboard!" : "📋 Copy WhatsApp Prompt"}
                      </button>
                    </div>
                    <ul className="text-xs text-amber-900 list-disc list-inside space-y-1">
                      {triageResult.validation.follow_up_questions.map((q, idx) => (
                        <li key={idx} className="font-medium">{q}</li>
                      ))}
                    </ul>
                  </div>
                )}

                {/* Structured Fields Grid */}
                <div className="bg-white border border-slate-200 rounded-2xl p-6 shadow-sm">
                  <h3 className="text-base font-bold text-slate-900 mb-4 flex items-center gap-2">
                    <span>📋</span> Extracted Request Schema
                  </h3>
                  <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 gap-4 text-xs">
                    <div className="bg-slate-50 p-3 rounded-xl border border-slate-200">
                      <span className="text-slate-500 font-semibold block mb-1">Blood Group</span>
                      <span className="text-base font-extrabold text-red-600">
                        {triageResult.extracted_fields.blood_group_required || "⚠️ Missing"}
                      </span>
                    </div>

                    <div className="bg-slate-50 p-3 rounded-xl border border-slate-200">
                      <span className="text-slate-500 font-semibold block mb-1">Units & Component</span>
                      <span className="text-sm font-bold text-slate-800">
                        {triageResult.extracted_fields.units_required
                          ? `${triageResult.extracted_fields.units_required} Unit(s)`
                          : "⚠️ Missing"}
                        {triageResult.extracted_fields.component_required && ` (${triageResult.extracted_fields.component_required})`}
                      </span>
                    </div>

                    <div className="bg-slate-50 p-3 rounded-xl border border-slate-200">
                      <span className="text-slate-500 font-semibold block mb-1">Hospital</span>
                      <span className="text-sm font-bold text-slate-800">
                        {triageResult.extracted_fields.hospital_name || "⚠️ Missing"}
                      </span>
                    </div>

                    <div className="bg-slate-50 p-3 rounded-xl border border-slate-200">
                      <span className="text-slate-500 font-semibold block mb-1">City / State</span>
                      <span className="text-sm font-bold text-slate-800">
                        {triageResult.extracted_fields.city_district || "Not specified"}
                        {triageResult.extracted_fields.state ? `, ${triageResult.extracted_fields.state}` : ""}
                      </span>
                    </div>

                    <div className="bg-slate-50 p-3 rounded-xl border border-slate-200">
                      <span className="text-slate-500 font-semibold block mb-1">Attendant Contact</span>
                      <span className="text-sm font-bold text-emerald-700">
                        {triageResult.extracted_fields.attendant_contact || "⚠️ Missing"}
                      </span>
                    </div>

                    <div className="bg-slate-50 p-3 rounded-xl border border-slate-200">
                      <span className="text-slate-500 font-semibold block mb-1">Required By</span>
                      <span className="text-sm font-bold text-slate-800">
                        {triageResult.extracted_fields.required_by_date || "Immediate"}
                      </span>
                    </div>

                    <div className="bg-slate-50 p-3 rounded-xl border border-slate-200">
                      <span className="text-slate-500 font-semibold block mb-1">Urgency Level</span>
                      <span className="text-sm font-bold text-red-700">
                        {triageResult.extracted_fields.urgency_level || "High"}
                      </span>
                    </div>

                    <div className="bg-slate-50 p-3 rounded-xl border border-slate-200">
                      <span className="text-slate-500 font-semibold block mb-1">Diagnosis / Reason</span>
                      <span className="text-sm font-bold text-slate-800">
                        {triageResult.extracted_fields.diagnosis_reason || "Medical"}
                      </span>
                    </div>
                  </div>
                </div>

                {/* Multilingual Action Card Component */}
                <div className="bg-white border-2 border-red-200 rounded-3xl p-6 sm:p-8 shadow-md space-y-4">
                  <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 pb-4">
                    <div>
                      <span className="text-xs font-extrabold uppercase tracking-widest text-red-600">
                        Official Action Card
                      </span>
                      <h3 className="text-xl font-bold text-slate-900">
                        {triageResult.action_card.request_id} — {triageResult.extracted_fields.blood_group_required || "Blood Request"}
                      </h3>
                    </div>

                    <div className="flex items-center gap-2">
                      <button
                        onClick={() => copyText(triageResult.action_card.whatsapp_broadcast_text, "broadcast")}
                        className="px-4 py-2 bg-emerald-600 text-white rounded-xl text-xs font-bold hover:bg-emerald-700 transition flex items-center gap-1.5 shadow"
                      >
                        {copiedBroadcast ? "✓ Copied!" : "📲 Copy WhatsApp Broadcast"}
                      </button>
                    </div>
                  </div>

                  {/* Safety Disclaimer Label */}
                  <div className="p-3 bg-slate-50 border border-slate-200 rounded-xl text-xs text-slate-600 font-medium">
                    {triageResult.action_card.verification_disclaimer}
                  </div>

                  {/* Broadcast Preview Box */}
                  <div className="bg-slate-900 text-slate-100 p-5 rounded-2xl font-mono text-xs whitespace-pre-line leading-relaxed shadow-inner">
                    {triageResult.action_card.whatsapp_broadcast_text}
                  </div>

                  {/* Next steps list */}
                  <div className="pt-2">
                    <h5 className="text-xs font-bold text-slate-900 uppercase tracking-wider mb-2">
                      Suggested Next Steps for Volunteers & Donors:
                    </h5>
                    <ul className="text-xs text-slate-600 space-y-1.5">
                      {triageResult.action_card.next_steps.map((step, idx) => (
                        <li key={idx} className="flex items-start gap-2">
                          <span className="text-emerald-600 font-bold">✓</span>
                          <span>{step}</span>
                        </li>
                      ))}
                    </ul>
                  </div>
                </div>
              </div>
            )}
          </div>
        )}

        {/* TAB 2: DATABASE VIEW (patient_side.csv) */}
        {activeTab === "database" && (
          <div className="space-y-6">
            {/* Filter Bar */}
            <div className="bg-white border border-slate-200 rounded-2xl p-5 shadow-sm flex flex-wrap items-center justify-between gap-4">
              <div className="flex flex-wrap items-center gap-3">
                <div>
                  <label className="block text-xs font-bold text-slate-600 mb-1">Blood Group:</label>
                  <select
                    value={selectedBg}
                    onChange={(e) => setSelectedBg(e.target.value)}
                    className="border border-slate-300 rounded-lg px-3 py-1.5 text-xs font-semibold"
                  >
                    {BLOOD_GROUPS.map((bg) => (
                      <option key={bg} value={bg}>{bg}</option>
                    ))}
                  </select>
                </div>

                <div>
                  <label className="block text-xs font-bold text-slate-600 mb-1">Urgency:</label>
                  <select
                    value={selectedUrgency}
                    onChange={(e) => setSelectedUrgency(e.target.value)}
                    className="border border-slate-300 rounded-lg px-3 py-1.5 text-xs font-semibold"
                  >
                    {URGENCIES.map((u) => (
                      <option key={u} value={u}>{u}</option>
                    ))}
                  </select>
                </div>

                <div>
                  <label className="block text-xs font-bold text-slate-600 mb-1">City / District:</label>
                  <input
                    type="text"
                    value={searchCity}
                    onChange={(e) => setSearchCity(e.target.value)}
                    placeholder="Search city..."
                    className="border border-slate-300 rounded-lg px-3 py-1.5 text-xs font-medium w-36"
                  />
                </div>
              </div>

              <div className="text-xs text-slate-500 font-medium">
                Showing <strong className="text-slate-900">{records.length}</strong> verified requests from <code className="bg-slate-100 px-1 py-0.5 rounded">patient_side.csv</code>
              </div>
            </div>

            {/* Records Table */}
            <div className="bg-white border border-slate-200 rounded-2xl shadow-sm overflow-hidden">
              {isLoadingDb ? (
                <div className="p-12 text-center text-sm text-slate-500">Loading database records...</div>
              ) : records.length === 0 ? (
                <div className="p-12 text-center text-sm text-slate-500">No requests match the selected filters.</div>
              ) : (
                <div className="overflow-x-auto">
                  <table className="w-full text-left text-xs border-collapse">
                    <thead>
                      <tr className="bg-slate-50 border-b border-slate-200 font-bold text-slate-700">
                        <th className="py-3 px-4">Request ID</th>
                        <th className="py-3 px-4">Patient</th>
                        <th className="py-3 px-4">Blood Group</th>
                        <th className="py-3 px-4">Units & Comp.</th>
                        <th className="py-3 px-4">Hospital & City</th>
                        <th className="py-3 px-4">Urgency</th>
                        <th className="py-3 px-4">Diagnosis</th>
                        <th className="py-3 px-4">Contact</th>
                        <th className="py-3 px-4 text-right">Action</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100 font-medium text-slate-800">
                      {records.map((r) => (
                        <tr key={r.Request_ID} className="hover:bg-slate-50 transition">
                          <td className="py-3 px-4 font-mono font-bold text-slate-900">{r.Request_ID}</td>
                          <td className="py-3 px-4">{r.Patient_First_Name} {r.Patient_Last_Name} ({r.Age}y)</td>
                          <td className="py-3 px-4">
                            <span className="inline-block px-2 py-0.5 bg-red-100 text-red-700 font-extrabold rounded-md">
                              {r.Blood_Group_Required}
                            </span>
                          </td>
                          <td className="py-3 px-4">{r.Units_Required} ({r.Component_Required})</td>
                          <td className="py-3 px-4">{r.Hospital_Name}, {r.City_District}</td>
                          <td className="py-3 px-4">
                            <span className={`px-2 py-0.5 rounded-full text-[10px] font-bold ${
                              r.Urgency_Level === "Critical" ? "bg-red-500 text-white" : r.Urgency_Level === "High" ? "bg-amber-100 text-amber-800" : "bg-slate-100 text-slate-700"
                            }`}>
                              {r.Urgency_Level}
                            </span>
                          </td>
                          <td className="py-3 px-4">{r.Diagnosis_Reason}</td>
                          <td className="py-3 px-4 text-emerald-700 font-semibold">{r.Attendant_Contact}</td>
                          <td className="py-3 px-4 text-right">
                            <button
                              onClick={() => handleViewRecordCard(r)}
                              className="px-2.5 py-1 bg-slate-900 text-white rounded-lg text-[11px] font-bold hover:bg-slate-800 transition"
                            >
                              Action Card
                            </button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>

            {/* Modal / Overlay for Database Action Card */}
            {selectedRecord && dbActionCard && (
              <div className="fixed inset-0 bg-slate-900/50 backdrop-blur-sm z-50 flex items-center justify-center p-4">
                <div className="bg-white rounded-3xl max-w-2xl w-full p-6 sm:p-8 shadow-2xl space-y-4 max-h-[90vh] overflow-y-auto">
                  <div className="flex items-center justify-between border-b pb-4">
                    <div>
                      <span className="text-xs font-bold text-red-600 uppercase tracking-widest">
                        Database Record Card
                      </span>
                      <h3 className="text-xl font-bold text-slate-900">
                        {dbActionCard.request_id} — {selectedRecord.Patient_First_Name} ({selectedRecord.Blood_Group_Required})
                      </h3>
                    </div>

                    <button
                      onClick={() => {
                        setSelectedRecord(null);
                        setDbActionCard(null);
                      }}
                      className="h-8 w-8 rounded-full bg-slate-100 flex items-center justify-center font-bold text-slate-600 hover:bg-slate-200"
                    >
                      ✕
                    </button>
                  </div>

                  {/* Language switch inside modal */}
                  <div className="flex items-center justify-between text-xs font-semibold text-slate-700">
                    <span>Card Language:</span>
                    <div className="flex gap-2">
                      {(["en", "hi", "te"] as const).map((lang) => (
                        <button
                          key={lang}
                          onClick={async () => {
                            setCardLang(lang);
                            const card = await generateActionCard(selectedRecord.Request_ID, undefined, lang);
                            setDbActionCard(card);
                          }}
                          className={`px-3 py-1 rounded-lg border text-xs font-bold ${
                            dbActionCard.language === lang
                              ? "bg-slate-900 text-white border-slate-900"
                              : "bg-white text-slate-700 border-slate-200"
                          }`}
                        >
                          {lang === "en" ? "English" : lang === "hi" ? "हिंदी" : "తెలుగు"}
                        </button>
                      ))}
                    </div>
                  </div>

                  {/* Broadcast Box */}
                  <div className="bg-slate-900 text-slate-100 p-5 rounded-2xl font-mono text-xs whitespace-pre-line leading-relaxed shadow-inner">
                    {dbActionCard.whatsapp_broadcast_text}
                  </div>

                  <div className="flex justify-end gap-3 pt-2">
                    <button
                      onClick={() => copyText(dbActionCard.whatsapp_broadcast_text, "broadcast")}
                      className="px-5 py-2.5 bg-emerald-600 text-white rounded-xl text-xs font-bold hover:bg-emerald-700 transition"
                    >
                      {copiedBroadcast ? "✓ Copied!" : "📲 Copy WhatsApp Broadcast"}
                    </button>
                  </div>
                </div>
              </div>
            )}
          </div>
        )}
      </main>
    </div>
  );
}

