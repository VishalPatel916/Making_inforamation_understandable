"use client";

import { useEffect, useRef, useState } from "react";
import {
  extractDocumentText,
  explainInformation,
  deleteSession,
} from "../lib/api";
import { LANGUAGES } from "../lib/i18n";
import { useLanguage } from "../components/LanguageProvider";
import FollowUpChat from "../components/FollowUpChat";
import SiteHeader from "../components/SiteHeader";
import SimpleMarkdown from "../components/SimpleMarkdown";

const ACCEPTED_TYPES = [
  ".pdf",
  ".docx",
  ".txt",
  ".jpg",
  ".jpeg",
  ".png",
];

const MAX_FILE_SIZE = 10 * 1024 * 1024; // 10 MB

export default function MyInformationPage() {
  const { language, t } = useLanguage();

  const [text, setText] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [error, setError] = useState("");
  const [isProcessing, setIsProcessing] = useState(false);
  const [extractedText, setExtractedText] = useState("");

  const [explanation, setExplanation] = useState("");
  const [isExplaining, setIsExplaining] = useState(false);
  const [explanationError, setExplanationError] = useState("");
  const [sessionId, setSessionId] = useState("");
  const [copiedLabel, setCopiedLabel] = useState("");

  const fileInputRef = useRef<HTMLInputElement>(null);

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

  function clearExplanation() {
    setExplanation("");
    setExplanationError("");
    setSessionId("");
  }

  function handleFileChange(
    event: React.ChangeEvent<HTMLInputElement>,
  ) {
    const selectedFile = event.target.files?.[0];

    if (!selectedFile) return;

    setError("");
    setExtractedText("");
    clearExplanation();

    const extension = selectedFile.name
      .split(".")
      .pop()
      ?.toLowerCase();

    if (!extension || !ACCEPTED_TYPES.includes(`.${extension}`)) {
      setError(t("errUnsupported"));

      setFile(null);
      event.target.value = "";
      return;
    }

    if (selectedFile.size > MAX_FILE_SIZE) {
      setError(t("errTooLarge"));

      setFile(null);
      event.target.value = "";
      return;
    }

    setFile(selectedFile);
  }

  function removeFile() {
    setFile(null);
    setExtractedText("");
    clearExplanation();

    if (fileInputRef.current) {
      fileInputRef.current.value = "";
    }
  }

  async function handleSubmit(
    event: React.SubmitEvent<HTMLFormElement>,
  ) {
    event.preventDefault();

    setError("");
    setExtractedText("");
    clearExplanation();

    if (!text.trim() && !file) {
      setError(t("errEmptyInput"));
      return;
    }

    // Pasted text can be used directly.
    if (!file) {
      setExtractedText(text.trim());
      return;
    }

    setIsProcessing(true);

    try {
      const result = await extractDocumentText(file);

      if (result.status === "no_text_found") {
        setError(result.message);
        return;
      }

      const extracted = result.text.trim();

      if (!extracted) {
        setError(t("errNoText"));
        return;
      }

      setExtractedText(extracted);
    } catch (err) {
      setError(err instanceof Error ? err.message : t("errGeneric"));
    } finally {
      setIsProcessing(false);
    }
  }

  async function handleExplainInformation() {
    setExplanation("");
    setExplanationError("");
    setSessionId("");

    const textToExplain = extractedText.trim();

    if (!textToExplain) {
      setExplanationError(t("errEmptyInput"));
      return;
    }

    setIsExplaining(true);

    try {
      const result = await explainInformation(textToExplain, language);
      setExplanation(result.explanation);
      setSessionId(result.session_id);
    } catch (err) {
      setExplanationError(
        err instanceof Error ? err.message : t("errGeneric"),
      );
    } finally {
      setIsExplaining(false);
    }
  }

  async function copyText(value: string, label: string) {
    try {
      await navigator.clipboard.writeText(value);
      setCopiedLabel(label);
      window.setTimeout(() => setCopiedLabel(""), 2000);
    } catch {
      setError(t("errCopy"));
    }
  }

  return (
    <>
      <SiteHeader />

      <main className="flex-1 bg-slate-50 text-slate-800">
        <section className="px-4 py-12 sm:px-6 sm:py-16">
          <div className="mx-auto max-w-3xl">
            <div className="text-center">
              <div className="mx-auto flex h-16 w-16 items-center justify-center rounded-2xl bg-emerald-100 text-3xl">
                📄
              </div>

              <p className="mt-6 text-sm font-semibold text-emerald-700">
                {t("myBadge")}
              </p>

              <h1 className="mt-3 text-3xl font-bold tracking-tight text-slate-900 sm:text-4xl">
                {t("myTitle")}
              </h1>

              <p className="mx-auto mt-4 max-w-xl leading-7 text-slate-600">
                {t("myIntro")}
              </p>
            </div>

            <div className="mt-10 space-y-7 rounded-3xl border border-slate-200 bg-white p-5 shadow-sm sm:p-9">
            {/* The chat below has its own form, so this one must close first. */}
            <form onSubmit={handleSubmit} className="space-y-7">
              {/* Text input */}
              <div>
                <label
                  htmlFor="information"
                  className="block text-base font-semibold text-slate-900"
                >
                  {t("opt1Label")}
                </label>

                <p className="mt-2 text-sm text-slate-500">{t("opt1Help")}</p>

                <textarea
                  id="information"
                  value={text}
                  onChange={(event) => {
                    setText(event.target.value);
                    setError("");
                    setExtractedText("");
                    clearExplanation();
                  }}
                  placeholder={t("opt1Placeholder")}
                  rows={6}
                  className="mt-4 w-full resize-y rounded-xl border border-slate-300 px-4 py-3 text-base leading-7 outline-none transition placeholder:text-slate-400 focus:border-emerald-500 focus:ring-4 focus:ring-emerald-100"
                />

                <p className="mt-2 text-right text-xs text-slate-400">
                  {t("characters", { count: text.length })}
                </p>
              </div>

              {/* Divider */}
              <div className="flex items-center gap-4">
                <div className="h-px flex-1 bg-slate-200" />
                <span className="text-sm font-medium text-slate-400">
                  {t("or")}
                </span>
                <div className="h-px flex-1 bg-slate-200" />
              </div>

              {/* File upload */}
              <div>
                <h2 className="text-base font-semibold text-slate-900">
                  {t("opt2Title")}
                </h2>

                <p className="mt-2 text-sm leading-6 text-slate-500">
                  {t("opt2Help")}
                </p>

                <input
                  ref={fileInputRef}
                  id="file-upload"
                  type="file"
                  accept=".pdf,.docx,.txt,.jpg,.jpeg,.png"
                  onChange={handleFileChange}
                  className="sr-only"
                />

                <label
                  htmlFor="file-upload"
                  className="mt-5 flex cursor-pointer flex-col items-center rounded-2xl border-2 border-dashed border-slate-300 px-5 py-8 text-center transition hover:border-emerald-400 hover:bg-emerald-50/50"
                >
                  <span className="text-4xl">📁</span>

                  <span className="mt-3 font-semibold text-slate-800">
                    {t("chooseFile")}
                  </span>

                  <span className="mt-2 text-sm text-slate-500">
                    {t("fileTypes")}
                  </span>

                  <span className="mt-1 text-xs text-slate-400">
                    {t("maxSize")}
                  </span>
                </label>

                {file && (
                  <div className="mt-4 flex items-center justify-between gap-4 rounded-xl border border-emerald-200 bg-emerald-50 p-4">
                    <div className="min-w-0">
                      <p className="truncate font-medium text-slate-800">
                        📎 {file.name}
                      </p>

                      <p className="mt-1 text-xs text-slate-500">
                        {(file.size / (1024 * 1024)).toFixed(2)} MB
                      </p>
                    </div>

                    <button
                      type="button"
                      onClick={removeFile}
                      className="min-h-11 shrink-0 rounded-lg px-3 py-2 text-sm font-medium text-red-600 hover:bg-red-100"
                    >
                      {t("remove")}
                    </button>
                  </div>
                )}
              </div>

              {/* Privacy note */}
              <div className="rounded-xl bg-slate-50 p-4">
                <p className="text-sm leading-6 text-slate-600">
                  <span className="font-semibold text-slate-800">
                    {t("privacyTitle")}
                  </span>{" "}
                  {t("privacyText")}
                </p>
              </div>

              {/* Errors */}
              {error && (
                <div
                  role="alert"
                  aria-live="polite"
                  className="rounded-xl border border-amber-200 bg-amber-50 p-4 text-sm leading-6 text-amber-800"
                >
                  {error}
                </div>
              )}

              {/* Extracted text */}
              {extractedText && (
                <section
                  aria-labelledby="extracted-text-heading"
                  className="rounded-xl border border-emerald-200 bg-emerald-50 p-5"
                >
                  <h2
                    id="extracted-text-heading"
                    className="text-lg font-semibold text-emerald-900"
                  >
                    {t("yourInfo")}
                  </h2>

                  <p className="mt-2 text-sm text-emerald-800">
                    {t("yourInfoReady")}
                  </p>

                  <pre className="mt-4 max-h-96 overflow-auto whitespace-pre-wrap break-words rounded-lg border border-emerald-100 bg-white p-4 font-sans text-sm leading-6 text-slate-700">
                    {extractedText}
                  </pre>

                  <button
                    type="button"
                    onClick={() => {
                      void copyText(extractedText, "text");
                    }}
                    className="mt-3 min-h-11 rounded-lg border border-emerald-300 bg-white px-4 py-2 text-sm font-medium text-emerald-800 hover:bg-emerald-100"
                  >
                    {copiedLabel === "text" ? t("copied") : t("copyExtracted")}
                  </button>
                </section>
              )}

              {/* Prepare text or extract document */}
              <button
                type="submit"
                disabled={isProcessing || isExplaining}
                className="flex min-h-14 w-full items-center justify-center gap-2 rounded-xl bg-slate-800 px-6 py-4 text-base font-semibold text-white transition hover:bg-slate-700 disabled:cursor-not-allowed disabled:opacity-60 focus:outline-none focus:ring-4 focus:ring-slate-200"
              >
                {isProcessing && (
                  <span
                    className="h-5 w-5 animate-spin rounded-full border-2 border-white border-t-transparent"
                    aria-hidden="true"
                  />
                )}

                {isProcessing
                  ? t("processing")
                  : file
                    ? t("extract")
                    : t("prepare")}

                {!isProcessing && <span aria-hidden="true">→</span>}
              </button>
            </form>

              {/* Gemini explanation */}
              {extractedText && (
                <section
                  aria-labelledby="explanation-section-heading"
                  className="space-y-4 border-t border-slate-200 pt-6"
                >
                  <div>
                    <h2
                      id="explanation-section-heading"
                      className="text-xl font-bold text-slate-900"
                    >
                      {t("readyTitle")}
                    </h2>

                    <p className="mt-2 text-sm leading-6 text-slate-600">
                      {t("readyText")}
                    </p>

                    <p className="mt-2 text-sm font-medium text-emerald-700">
                      🌐 {t("answerLanguageNote", { language: languageName })}
                    </p>
                  </div>

                  <button
                    type="button"
                    onClick={handleExplainInformation}
                    disabled={isExplaining || isProcessing}
                    className="flex min-h-14 w-full items-center justify-center gap-2 rounded-xl bg-emerald-600 px-6 py-4 text-base font-semibold text-white transition hover:bg-emerald-700 disabled:cursor-not-allowed disabled:opacity-50 focus:outline-none focus:ring-4 focus:ring-emerald-200"
                  >
                    {isExplaining ? (
                      <>
                        <span
                          className="h-5 w-5 animate-spin rounded-full border-2 border-white border-t-transparent"
                          aria-hidden="true"
                        />
                        {t("explaining")}
                      </>
                    ) : (
                      t("explainButton")
                    )}
                  </button>

                  {explanationError && (
                    <div
                      role="alert"
                      className="rounded-xl border border-red-200 bg-red-50 p-4 text-sm leading-6 text-red-700"
                    >
                      {explanationError}
                    </div>
                  )}

                  {explanation && (
                    <div
                      aria-live="polite"
                      aria-labelledby="simple-explanation-heading"
                      className="rounded-2xl border border-emerald-200 bg-white p-5 shadow-sm sm:p-8"
                    >
                      <div className="flex items-center gap-3">
                        <div className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl bg-emerald-100 text-xl">
                          💡
                        </div>

                        <div>
                          <h2
                            id="simple-explanation-heading"
                            className="text-xl font-bold text-slate-900"
                          >
                            {t("explanationTitle")}
                          </h2>

                          <p className="text-sm text-slate-500">
                            {t("generatedBy")}
                          </p>
                        </div>
                      </div>

                      <div className="mt-6 text-base leading-8 text-slate-700">
                        <SimpleMarkdown text={explanation} />
                      </div>

                      <button
                        type="button"
                        onClick={() => {
                          void copyText(explanation, "explanation");
                        }}
                        className="mt-6 min-h-11 rounded-lg border border-slate-300 px-4 py-2 text-sm font-medium text-slate-700 transition hover:bg-slate-50"
                      >
                        {copiedLabel === "explanation"
                          ? t("copied")
                          : t("copyExplanation")}
                      </button>

                      <p className="mt-6 text-sm leading-6 text-amber-800">
                        <strong>{t("aiImportant")}</strong> {t("aiWarning")}
                      </p>
                    </div>
                  )}

                  {/* Follow-up chat (FR-17 to FR-21) */}
                  {sessionId && (
                    <FollowUpChat key={sessionId} sessionId={sessionId} />
                  )}
                </section>
              )}
            </div>
          </div>
        </section>
      </main>
    </>
  );
}
