"use client";

import { useEffect, useRef, useState } from "react";
import {
  deleteSession,
  extractDocumentText,
  platformAsk,
  type Source,
} from "../lib/api";
import { LANGUAGES, type TranslationKey } from "../lib/i18n";
import { useLanguage } from "../components/LanguageProvider";
import FollowUpChat from "../components/FollowUpChat";
import SiteHeader from "../components/SiteHeader";
import SimpleMarkdown from "../components/SimpleMarkdown";
import SourceList from "../components/SourceList";

type Role = "patient" | "donor";

// `value` is sent to the backend and added to the knowledge-base search.
const topics: Record<Role, { value: string; label: TranslationKey }[]> = {
  patient: [
    { value: "Healthcare Information", label: "topicHealthcare" },
    { value: "Government Health Schemes", label: "topicSchemes" },
    { value: "Understanding Medical Documents", label: "topicMedicalDocs" },
    { value: "Patient Support", label: "topicPatientSupport" },
    { value: "Thalassemia care and treatment", label: "topicThalassemia" },
    { value: "Benefits, concessions and government schemes for patients", label: "topicBenefits" },
  ],
  donor: [
    { value: "Blood Donation", label: "topicBloodDonation" },
    { value: "Donor Eligibility", label: "topicEligibility" },
    { value: "Donation Preparation", label: "topicPreparation" },
    { value: "Blood Donation Process", label: "topicProcess" },
  ],
};

const acceptedExtensions = [
  ".pdf",
  ".docx",
  ".txt",
  ".jpg",
  ".jpeg",
  ".png",
];

const MAX_FILE_SIZE = 10 * 1024 * 1024;

type Stage = "idle" | "reading" | "answering";

export default function PlatformPage() {
  const { language, t } = useLanguage();

  const [role, setRole] = useState<Role>("patient");
  const [topic, setTopic] = useState("");
  const [question, setQuestion] = useState("");
  const [file, setFile] = useState<File | null>(null);
  // Text extracted from the uploaded file; kept only in this tab's memory.
  const [documentText, setDocumentText] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [stage, setStage] = useState<Stage>("idle");

  const [answer, setAnswer] = useState("");
  const [answerRole, setAnswerRole] = useState<Role>("patient");
  const [answerUsedDocument, setAnswerUsedDocument] = useState(false);
  const [sources, setSources] = useState<Source[]>([]);
  const [sessionId, setSessionId] = useState("");
  const [copied, setCopied] = useState(false);

  const fileInputRef = useRef<HTMLInputElement>(null);
  const isBusy = stage !== "idle";

  const languageName =
    LANGUAGES.find((l) => l.code === language)?.native ?? "English";

  // Delete the backend session (document text + chat) when it is replaced,
  // when the user leaves the page, or when the tab is closed (FR-27i, FR-27l).
  useEffect(() => {
    function cleanup() {
      if (sessionId) {
        void deleteSession(sessionId);
      }
    }

    window.addEventListener("pagehide", cleanup);
    return () => {
      cleanup();
      window.removeEventListener("pagehide", cleanup);
    };
  }, [sessionId]);

  function clearAnswer() {
    setAnswer("");
    setAnswerUsedDocument(false);
    setSources([]);
    setSessionId("");
  }

  function handleRoleChange(newRole: Role) {
    if (newRole === role) return;
    setRole(newRole);
    setTopic("");
    setError("");
    setNotice("");
    clearAnswer();
  }

  function handleFileChange(
    event: React.ChangeEvent<HTMLInputElement>,
  ) {
    const selectedFile = event.target.files?.[0];

    if (!selectedFile) return;

    setError("");
    setNotice("");

    const extension = selectedFile.name
      .split(".")
      .pop()
      ?.toLowerCase();

    if (
      !extension ||
      !acceptedExtensions.includes(`.${extension}`)
    ) {
      setError(t("errUnsupported"));
      event.target.value = "";
      return;
    }

    if (selectedFile.size > MAX_FILE_SIZE) {
      setError(t("errTooLarge"));
      event.target.value = "";
      return;
    }

    // A new document replaces the old one and any answer based on it.
    setFile(selectedFile);
    setDocumentText("");
    if (answerUsedDocument) clearAnswer();
  }

  // FR-27j: the user can delete their document at any time.
  function deleteDocument() {
    setFile(null);
    setDocumentText("");
    setError("");

    // Answers and chat built from the document are removed with it (FR-27l).
    if (answerUsedDocument) clearAnswer();

    if (fileInputRef.current) {
      fileInputRef.current.value = "";
    }

    setNotice(t("docDeleted"));
  }

  async function handleSubmit(event: React.SubmitEvent<HTMLFormElement>) {
    event.preventDefault();
    setError("");
    setNotice("");

    if (!question.trim() && !file) {
      setError(t("errNeedQuestion"));
      return;
    }

    clearAnswer();

    try {
      let docText = documentText;

      if (file && !docText) {
        setStage("reading");
        const result = await extractDocumentText(file);
        docText = result.text.trim();

        if (result.status === "no_text_found" || !docText) {
          setError(result.message || t("errNoText"));
          return;
        }

        setDocumentText(docText);
      }

      setStage("answering");
      const result = await platformAsk(
        role,
        topic,
        question.trim(),
        docText,
        language,
      );

      setAnswer(result.answer);
      setAnswerRole(role);
      setAnswerUsedDocument(result.has_document);
      setSources(result.sources ?? []);
      setSessionId(result.session_id);
    } catch (err) {
      setError(err instanceof Error ? err.message : t("errGeneric"));
    } finally {
      setStage("idle");
    }
  }

  async function copyAnswer() {
    try {
      await navigator.clipboard.writeText(answer);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
    } catch {
      setError(t("errCopy"));
    }
  }

  const roleCards: { value: Role; icon: string; title: TranslationKey; desc: TranslationKey }[] = [
    { value: "patient", icon: "🧑‍⚕️", title: "patient", desc: "patientDesc" },
    { value: "donor", icon: "🩸", title: "donor", desc: "donorDesc" },
  ];

  return (
    <>
      <SiteHeader />

      <main className="flex-1 bg-slate-50 text-slate-800">
        {/* Introduction */}
        <section className="px-4 pb-8 pt-12 text-center sm:px-6 sm:pt-16">
          <div className="mx-auto flex h-16 w-16 items-center justify-center rounded-2xl bg-emerald-100 text-3xl">
            💬
          </div>

          <p className="mt-6 text-sm font-semibold text-emerald-700">
            {t("platBadge")}
          </p>

          <h1 className="mt-3 text-3xl font-bold tracking-tight text-slate-900 sm:text-4xl">
            {t("platTitle")}
          </h1>

          <p className="mx-auto mt-4 max-w-2xl leading-7 text-slate-600">
            {t("platIntro")}
          </p>
        </section>

        <section className="mx-auto max-w-3xl px-4 pb-16 sm:px-6">
          {/* Role selection */}
          <div className="rounded-3xl border border-slate-200 bg-white p-5 shadow-sm sm:p-8">
            <h2 className="text-lg font-bold text-slate-900">{t("whoTitle")}</h2>

            <p className="mt-2 text-sm text-slate-500">{t("whoHelp")}</p>

            <div className="mt-5 grid gap-4 sm:grid-cols-2">
              {roleCards.map((card) => (
                <button
                  key={card.value}
                  type="button"
                  onClick={() => handleRoleChange(card.value)}
                  aria-pressed={role === card.value}
                  disabled={isBusy}
                  className={`rounded-2xl border p-5 text-left transition disabled:cursor-not-allowed ${
                    role === card.value
                      ? "border-emerald-500 bg-emerald-50 ring-2 ring-emerald-100"
                      : "border-slate-200 hover:border-emerald-300"
                  }`}
                >
                  <span className="text-3xl">{card.icon}</span>

                  <span className="mt-3 block text-lg font-bold text-slate-900">
                    {t(card.title)}
                  </span>

                  <span className="mt-1 block text-sm leading-6 text-slate-600">
                    {t(card.desc)}
                  </span>

                  {role === card.value && (
                    <span className="mt-3 block text-sm font-semibold text-emerald-700">
                      {t("selected")}
                    </span>
                  )}
                </button>
              ))}
            </div>
          </div>

          {/* Question form */}
          <form
            onSubmit={handleSubmit}
            className="mt-6 space-y-7 rounded-3xl border border-slate-200 bg-white p-5 shadow-sm sm:p-8"
          >
            {/* Topic */}
            <div>
              <h2 className="text-lg font-bold text-slate-900">
                {t("topicTitle")}
              </h2>

              <p className="mt-2 text-sm text-slate-500">{t("topicHelp")}</p>

              <label
                htmlFor="topic"
                className="mt-4 block text-sm font-medium text-slate-700"
              >
                {t("topicLabel")}
              </label>

              <select
                id="topic"
                value={topic}
                onChange={(event) => setTopic(event.target.value)}
                className="mt-2 min-h-12 w-full rounded-xl border border-slate-300 bg-white px-4 py-3 text-base outline-none focus:border-emerald-500 focus:ring-4 focus:ring-emerald-100"
              >
                <option value="">{t("topicPlaceholder")}</option>

                {topics[role].map((item) => (
                  <option key={item.value} value={item.value}>
                    {t(item.label)}
                  </option>
                ))}
              </select>
            </div>

            {/* Question */}
            <div>
              <h2 className="text-lg font-bold text-slate-900">
                {t("questionTitle")}
              </h2>

              <label
                htmlFor="question"
                className="mt-4 block text-sm font-medium text-slate-700"
              >
                {t("questionLabel")}
              </label>

              <textarea
                id="question"
                value={question}
                onChange={(event) => setQuestion(event.target.value)}
                rows={4}
                placeholder={t("questionPlaceholder")}
                className="mt-2 w-full resize-y rounded-xl border border-slate-300 px-4 py-3 text-base leading-7 outline-none placeholder:text-slate-400 focus:border-emerald-500 focus:ring-4 focus:ring-emerald-100"
              />
            </div>

            {/* Optional document */}
            <div>
              <h2 className="text-base font-bold text-slate-900">
                {t("docTitle")}
              </h2>

              <p className="mt-2 text-sm leading-6 text-slate-500">
                {t("docHelp")}
              </p>

              <input
                ref={fileInputRef}
                id="platform-file"
                type="file"
                accept=".pdf,.docx,.txt,.jpg,.jpeg,.png"
                onChange={handleFileChange}
                disabled={isBusy}
                className="sr-only"
              />

              {!file && (
                <label
                  htmlFor="platform-file"
                  className="mt-4 flex cursor-pointer flex-col items-center rounded-2xl border-2 border-dashed border-slate-300 px-5 py-7 text-center transition hover:border-emerald-400 hover:bg-emerald-50/50"
                >
                  <span className="text-3xl">📁</span>

                  <span className="mt-3 font-semibold text-slate-800">
                    {t("uploadDoc")}
                  </span>

                  <span className="mt-2 text-sm text-slate-500">
                    {t("fileTypes")} · {t("maxSize")}
                  </span>
                </label>
              )}

              {file && (
                <div className="mt-4 flex flex-col gap-3 rounded-xl border border-emerald-200 bg-emerald-50 p-4 sm:flex-row sm:items-center sm:justify-between">
                  <div className="min-w-0">
                    <p className="text-xs font-semibold uppercase tracking-wide text-emerald-700">
                      {t("docInUse")}
                    </p>
                    <p className="mt-1 truncate text-sm font-medium text-slate-800">
                      📎 {file.name}
                    </p>
                    <p className="mt-1 text-xs text-slate-500">
                      {(file.size / (1024 * 1024)).toFixed(2)} MB
                    </p>
                  </div>

                  <button
                    type="button"
                    onClick={deleteDocument}
                    disabled={isBusy}
                    className="min-h-11 shrink-0 rounded-lg border border-red-200 bg-white px-4 py-2 text-sm font-semibold text-red-600 hover:bg-red-50 disabled:opacity-50"
                  >
                    {t("deleteDoc")}
                  </button>
                </div>
              )}
            </div>

            {/* Privacy */}
            <div className="rounded-xl bg-slate-50 p-4">
              <p className="text-sm leading-6 text-slate-600">
                <span className="font-semibold text-slate-800">
                  {t("privacyTitle")}
                </span>{" "}
                {t("privacyText")}
              </p>
            </div>

            {/* Feedback */}
            {error && (
              <div
                role="alert"
                className="rounded-xl border border-amber-200 bg-amber-50 p-4 text-sm text-amber-800"
              >
                {error}
              </div>
            )}

            {notice && (
              <div
                role="status"
                className="rounded-xl border border-emerald-200 bg-emerald-50 p-4 text-sm text-emerald-800"
              >
                ✓ {notice}
              </div>
            )}

            <p className="text-center text-sm font-medium text-emerald-700">
              🌐 {t("answerLanguageNote", { language: languageName })}
            </p>

            <button
              type="submit"
              disabled={isBusy}
              className="flex min-h-14 w-full items-center justify-center gap-2 rounded-xl bg-emerald-600 px-6 py-4 text-base font-semibold text-white transition hover:bg-emerald-700 focus:outline-none focus:ring-4 focus:ring-emerald-200 disabled:cursor-not-allowed disabled:opacity-60"
            >
              {isBusy ? (
                <>
                  <span
                    className="h-5 w-5 animate-spin rounded-full border-2 border-white border-t-transparent"
                    aria-hidden="true"
                  />
                  {stage === "reading" ? t("processing") : t("findingAnswer")}
                </>
              ) : (
                <>
                  {t("findAnswer")}
                  <span aria-hidden="true">→</span>
                </>
              )}
            </button>
          </form>

          {/* Answer (FR-27c to FR-27g) — outside the form because the chat has its own form */}
          {answer && (
            <div
              aria-live="polite"
              aria-labelledby="platform-answer-heading"
              className="mt-6 rounded-3xl border border-emerald-200 bg-white p-5 shadow-sm sm:p-8"
            >
              <div className="flex items-center gap-3">
                <div className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl bg-emerald-100 text-xl">
                  💡
                </div>

                <div>
                  <h2
                    id="platform-answer-heading"
                    className="text-xl font-bold text-slate-900"
                  >
                    {t("answerTitle")}
                  </h2>

                  <p className="text-sm text-slate-500">
                    {t("answerFor", { role: t(answerRole) })} ·{" "}
                    {t("generatedBy")}
                  </p>
                </div>
              </div>

              {answerUsedDocument && (
                <p className="mt-5 rounded-xl bg-slate-50 p-3 text-sm leading-6 text-slate-600">
                  {t("sourceLegend")}
                </p>
              )}

              <div className="mt-6 text-base leading-8 text-slate-700">
                <SimpleMarkdown text={answer} />
              </div>

              <SourceList sources={sources} />

              <button
                type="button"
                onClick={() => {
                  void copyAnswer();
                }}
                className="mt-6 min-h-11 rounded-lg border border-slate-300 px-4 py-2 text-sm font-medium text-slate-700 transition hover:bg-slate-50"
              >
                {copied ? t("copied") : t("copyAnswer")}
              </button>

              <p className="mt-6 text-sm leading-6 text-amber-800">
                <strong>{t("aiImportant")}</strong> {t("aiWarning")}
              </p>

              {/* Follow-up chat (FR-17 to FR-21) */}
              {sessionId && (
                <FollowUpChat key={sessionId} sessionId={sessionId} />
              )}
            </div>
          )}
        </section>
      </main>
    </>
  );
}
