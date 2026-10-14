"use client";

import type { Source } from "../lib/api";
import { useLanguage } from "./LanguageProvider";

// Lists the platform sources an answer cites as [1], [2]... (FR-27d).
export default function SourceList({
  sources,
  compact = false,
}: {
  sources: Source[];
  compact?: boolean;
}) {
  const { t } = useLanguage();

  if (sources.length === 0) return null;

  return (
    <div
      className={
        compact
          ? "mt-3 border-t border-slate-100 pt-2"
          : "mt-6 rounded-xl border border-slate-200 bg-slate-50 p-4"
      }
    >
      <p
        className={`font-semibold text-slate-800 ${compact ? "text-xs" : "text-sm"}`}
      >
        📚 {t("sourcesTitle")}
      </p>

      <ol className={`mt-2 space-y-1.5 ${compact ? "text-xs" : "text-sm"}`}>
        {sources.map((source) => (
          <li key={source.ids.join("-")} className="flex gap-2 leading-6 text-slate-600">
            <span className="shrink-0 font-semibold text-emerald-700">
              [{source.ids.join(", ")}]
            </span>
            <span className="min-w-0">
              {source.url ? (
                <a
                  href={source.url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="font-medium text-emerald-700 underline hover:text-emerald-800"
                >
                  {source.title}
                </a>
              ) : (
                <span className="font-medium text-slate-800">{source.title}</span>
              )}
              {source.source_name && <> — {source.source_name}</>}
              {source.page && <>, {t("sourcePage", { page: source.page })}</>}
            </span>
          </li>
        ))}
      </ol>
    </div>
  );
}
