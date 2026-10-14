"use client";

import Link from "next/link";
import { phoneHref, useContactInfo } from "../lib/contact";
import { useLanguage } from "./LanguageProvider";

export default function Footer() {
  const { t } = useLanguage();
  const contact = useContactInfo();

  return (
    <footer className="border-t border-slate-200 bg-white px-6 py-8">
      <div className="mx-auto flex max-w-6xl flex-col gap-6 sm:flex-row sm:items-start sm:justify-between">
        {/* Brand */}
        <div>
          <p className="font-bold text-slate-800">{t("footerTitle")}</p>
          <p className="mt-1 text-sm text-slate-500">{t("footerTagline")}</p>
        </div>

        {/* Quick links */}
        <nav className="flex flex-col gap-2 text-sm">
          <Link href="/" className="text-slate-600 transition hover:text-emerald-600">
            {t("navHome")}
          </Link>
          <Link
            href="/my-information"
            className="text-slate-600 transition hover:text-emerald-600"
          >
            {t("navMyInfo")}
          </Link>
          <Link
            href="/platform"
            className="text-slate-600 transition hover:text-emerald-600"
          >
            {t("navPlatform")}
          </Link>
          <Link
            href="/contact"
            className="text-slate-600 transition hover:text-emerald-600"
          >
            {t("navContact")}
          </Link>
        </nav>

        {/* Blood Warriors contact (FR-27m, FR-27n) */}
        <div className="rounded-xl border border-emerald-200 bg-emerald-50 p-4">
          <p className="text-sm font-semibold text-emerald-800">
            🩸 {contact.name}
          </p>
          <p className="mt-1 text-sm text-slate-600">
            📧{" "}
            <a
              href={`mailto:${contact.email}`}
              className="text-emerald-700 underline hover:text-emerald-800"
            >
              {contact.email}
            </a>
          </p>
          <p className="mt-1 text-sm text-slate-600">
            📞{" "}
            <a
              href={phoneHref(contact.phone)}
              className="text-emerald-700 underline hover:text-emerald-800"
            >
              {contact.phone}
            </a>
          </p>
        </div>
      </div>

      <div className="mx-auto mt-6 max-w-6xl border-t border-slate-100 pt-4 text-center">
        <p className="text-xs text-slate-400">English · हिंदी · తెలుగు</p>
      </div>
    </footer>
  );
}
