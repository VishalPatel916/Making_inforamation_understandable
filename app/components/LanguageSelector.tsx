"use client";

import { useState } from "react";
import { LANGUAGES } from "../lib/i18n";
import { useLanguage } from "./LanguageProvider";

export default function LanguageSelector() {
  const { language, setLanguage, t } = useLanguage();
  const [isOpen, setIsOpen] = useState(false);

  const current =
    LANGUAGES.find((l) => l.code === language) || LANGUAGES[0];

  return (
    <div className="relative">
      <button
        type="button"
        onClick={() => setIsOpen(!isOpen)}
        className="flex min-h-11 items-center gap-2 rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm font-medium text-slate-700 shadow-sm transition hover:bg-slate-50"
        aria-expanded={isOpen}
        aria-haspopup="listbox"
        aria-label={t("chooseLanguage")}
      >
        <span className="text-base" aria-hidden="true">🌐</span>
        <span>{current.native}</span>
        <svg
          className={`h-4 w-4 transition-transform ${isOpen ? "rotate-180" : ""}`}
          fill="none"
          viewBox="0 0 24 24"
          stroke="currentColor"
          strokeWidth={2}
          aria-hidden="true"
        >
          <path strokeLinecap="round" strokeLinejoin="round" d="M19 9l-7 7-7-7" />
        </svg>
      </button>

      {isOpen && (
        <>
          <div
            className="fixed inset-0 z-10"
            onClick={() => setIsOpen(false)}
          />

          <ul
            role="listbox"
            aria-label={t("chooseLanguage")}
            className="absolute right-0 z-20 mt-2 w-44 overflow-hidden rounded-xl border border-slate-200 bg-white shadow-lg"
          >
            {LANGUAGES.map((lang) => (
              <li key={lang.code}>
                <button
                  type="button"
                  role="option"
                  aria-selected={language === lang.code}
                  onClick={() => {
                    setLanguage(lang.code);
                    setIsOpen(false);
                  }}
                  className={`flex w-full items-center gap-3 px-4 py-3 text-left text-sm transition hover:bg-emerald-50 ${
                    language === lang.code
                      ? "bg-emerald-50 font-semibold text-emerald-700"
                      : "text-slate-700"
                  }`}
                >
                  <span className="font-medium">{lang.native}</span>
                  <span className="text-slate-400">{lang.label}</span>
                  {language === lang.code && (
                    <span className="ml-auto text-emerald-600">✓</span>
                  )}
                </button>
              </li>
            ))}
          </ul>
        </>
      )}
    </div>
  );
}
