"use client";

import { useState } from "react";
import { sendChatMessage, type Source } from "../lib/api";
import { useLanguage } from "./LanguageProvider";
import SimpleMarkdown from "./SimpleMarkdown";
import SourceList from "./SourceList";

interface ChatMessage {
  role: "user" | "assistant";
  content: string;
  sources?: Source[];
}

interface FollowUpChatProps {
  sessionId: string;
}

export default function FollowUpChat({ sessionId }: FollowUpChatProps) {
  const { language, t } = useLanguage();
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState("");
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState("");

  async function handleSend(e: React.SubmitEvent<HTMLFormElement>) {
    e.preventDefault();

    const trimmed = input.trim();
    if (!trimmed || isLoading) return;

    setError("");
    setMessages((prev) => [...prev, { role: "user", content: trimmed }]);
    setInput("");
    setIsLoading(true);

    try {
      const result = await sendChatMessage(sessionId, trimmed, language);
      setMessages((prev) => [
        ...prev,
        { role: "assistant", content: result.answer, sources: result.sources },
      ]);
    } catch (err) {
      setError(err instanceof Error ? err.message : t("errGeneric"));
    } finally {
      setIsLoading(false);
    }
  }

  return (
    <section className="mt-6 space-y-4 border-t border-slate-200 pt-6">
      <div className="flex items-center gap-3">
        <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-blue-100 text-lg">
          💬
        </div>
        <div>
          <h2 className="text-lg font-bold text-slate-900">{t("chatTitle")}</h2>
          <p className="text-sm text-slate-500">{t("chatSubtitle")}</p>
        </div>
      </div>

      {/* Chat history */}
      {messages.length > 0 && (
        <div
          aria-live="polite"
          className="max-h-[32rem] space-y-3 overflow-y-auto rounded-xl border border-slate-200 bg-slate-50 p-4"
        >
          {messages.map((msg, i) => (
            <div
              key={i}
              className={`flex ${msg.role === "user" ? "justify-end" : "justify-start"}`}
            >
              <div
                className={`max-w-[85%] rounded-2xl px-4 py-3 text-sm leading-6 ${
                  msg.role === "user"
                    ? "bg-emerald-600 text-white"
                    : "border border-slate-200 bg-white text-slate-700"
                }`}
              >
                {msg.role === "user" ? (
                  <div className="whitespace-pre-wrap break-words">
                    {msg.content}
                  </div>
                ) : (
                  <>
                    <SimpleMarkdown text={msg.content} />
                    <SourceList sources={msg.sources ?? []} compact />
                  </>
                )}
              </div>
            </div>
          ))}

          {isLoading && (
            <div className="flex justify-start">
              <div className="flex items-center gap-2 rounded-2xl border border-slate-200 bg-white px-4 py-3 text-sm text-slate-500">
                <span
                  className="h-4 w-4 animate-spin rounded-full border-2 border-slate-300 border-t-transparent"
                  aria-hidden="true"
                />
                {t("chatThinking")}
              </div>
            </div>
          )}
        </div>
      )}

      {error && (
        <div
          role="alert"
          className="rounded-xl border border-red-200 bg-red-50 p-3 text-sm text-red-700"
        >
          {error}
        </div>
      )}

      {/* Input */}
      <form onSubmit={handleSend} className="flex gap-3">
        <input
          type="text"
          value={input}
          onChange={(e) => setInput(e.target.value)}
          placeholder={t("chatPlaceholder")}
          aria-label={t("chatPlaceholder")}
          className="min-h-12 min-w-0 flex-1 rounded-xl border border-slate-300 px-4 py-3 text-base outline-none transition placeholder:text-slate-400 focus:border-emerald-500 focus:ring-4 focus:ring-emerald-100"
          disabled={isLoading}
        />
        <button
          type="submit"
          disabled={isLoading || !input.trim()}
          className="min-h-12 shrink-0 rounded-xl bg-emerald-600 px-5 py-3 text-base font-semibold text-white transition hover:bg-emerald-700 disabled:cursor-not-allowed disabled:opacity-50"
        >
          {isLoading ? "..." : t("chatAsk")}
        </button>
      </form>

      <p className="text-xs text-slate-400">{t("chatDisclaimer")}</p>
    </section>
  );
}
