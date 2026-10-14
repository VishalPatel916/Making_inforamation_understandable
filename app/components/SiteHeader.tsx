"use client";

import Link from "next/link";
import LanguageSelector from "./LanguageSelector";
import { useLanguage } from "./LanguageProvider";

export default function SiteHeader({ showBack = true }: { showBack?: boolean }) {
  const { t } = useLanguage();

  return (
    <header className="border-b border-slate-200 bg-white">
      <div className="mx-auto flex max-w-6xl items-center justify-between gap-3 px-4 py-4 sm:px-6 sm:py-5">
        <Link href="/" className="flex min-w-0 items-center gap-3">
          <div className="flex h-11 w-11 shrink-0 items-center justify-center rounded-2xl bg-emerald-100 text-2xl">
            💚
          </div>

          <div className="min-w-0">
            <p className="truncate font-bold tracking-tight text-slate-900">
              {t("brandName")}
            </p>
            <p className="hidden truncate text-xs text-slate-500 sm:block">
              {t("brandTagline")}
            </p>
          </div>
        </Link>

        <div className="flex shrink-0 items-center gap-2 sm:gap-3">
          <LanguageSelector />

          {showBack && (
            <Link
              href="/"
              className="flex min-h-11 items-center rounded-lg px-3 py-2 text-sm font-medium text-slate-600 hover:bg-slate-100"
            >
              {t("back")}
            </Link>
          )}
        </div>
      </div>
    </header>
  );
}
