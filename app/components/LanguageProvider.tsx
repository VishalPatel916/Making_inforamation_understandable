"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useSyncExternalStore,
} from "react";
import {
  translate,
  type Language,
  type TranslationKey,
} from "../lib/i18n";

const STORAGE_KEY = "miu-language";

// A tiny external store so every page shares one language choice, and the
// server render (always English) hydrates without a mismatch.
let currentLanguage: Language | null = null;
const listeners = new Set<() => void>();

function readStoredLanguage(): Language {
  try {
    const stored = window.localStorage.getItem(STORAGE_KEY);
    if (stored === "en" || stored === "hi" || stored === "te") {
      return stored;
    }
  } catch {
    // Storage can be blocked (private mode); fall back to English.
  }
  return "en";
}

function getSnapshot(): Language {
  if (currentLanguage === null) {
    currentLanguage = readStoredLanguage();
  }
  return currentLanguage;
}

function getServerSnapshot(): Language {
  return "en";
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

function storeLanguage(language: Language) {
  currentLanguage = language;
  try {
    window.localStorage.setItem(STORAGE_KEY, language);
  } catch {
    // Ignore — the choice still applies for this visit.
  }
  listeners.forEach((listener) => listener());
}

interface LanguageContextValue {
  language: Language;
  setLanguage: (language: Language) => void;
  t: (key: TranslationKey, vars?: Record<string, string | number>) => string;
}

const LanguageContext = createContext<LanguageContextValue | null>(null);

export default function LanguageProvider({
  children,
}: {
  children: React.ReactNode;
}) {
  const language = useSyncExternalStore(
    subscribe,
    getSnapshot,
    getServerSnapshot,
  );

  useEffect(() => {
    document.documentElement.lang = language;
  }, [language]);

  const t = useCallback(
    (key: TranslationKey, vars?: Record<string, string | number>) =>
      translate(language, key, vars),
    [language],
  );

  return (
    <LanguageContext.Provider
      value={{ language, setLanguage: storeLanguage, t }}
    >
      {children}
    </LanguageContext.Provider>
  );
}

export function useLanguage(): LanguageContextValue {
  const context = useContext(LanguageContext);
  if (!context) {
    throw new Error("useLanguage must be used inside <LanguageProvider>.");
  }
  return context;
}
