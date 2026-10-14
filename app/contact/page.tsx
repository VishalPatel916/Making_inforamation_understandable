"use client";

import SiteHeader from "../components/SiteHeader";
import { useLanguage } from "../components/LanguageProvider";
import {
  phoneHref,
  useContactInfo,
  websiteLabel,
} from "../lib/contact";
import type { TranslationKey } from "../lib/i18n";

const whenToContact: TranslationKey[] = [
  "when1",
  "when2",
  "when3",
  "when4",
  "when5",
];

export default function ContactPage() {
  const { t } = useLanguage();
  const contact = useContactInfo();

  return (
    <>
      <SiteHeader />

      <main className="flex-1 bg-slate-50 text-slate-800">
        <section className="px-4 py-12 sm:px-6 sm:py-16">
          <div className="mx-auto max-w-3xl">
            <div className="text-center">
              <div className="mx-auto flex h-16 w-16 items-center justify-center rounded-2xl bg-emerald-100 text-3xl">
                📞
              </div>

              <p className="mt-6 text-sm font-semibold text-emerald-700">
                {t("contactBadge")}
              </p>

              <h1 className="mt-3 text-3xl font-bold tracking-tight text-slate-900 sm:text-4xl">
                {t("contactTitle")}
              </h1>

              <p className="mx-auto mt-4 max-w-xl leading-7 text-slate-600">
                {t("contactIntro")}
              </p>
            </div>

            {/* Blood Warriors Card */}
            <div className="mt-10 rounded-3xl border border-slate-200 bg-white p-6 shadow-sm sm:p-10">
              <div className="flex items-center gap-4">
                <div className="flex h-14 w-14 items-center justify-center rounded-2xl bg-red-100 text-3xl">
                  🩸
                </div>
                <div>
                  <h2 className="text-2xl font-bold text-slate-900">
                    {contact.name}
                  </h2>
                  <p className="text-sm text-slate-500">{t("ngoSubtitle")}</p>
                </div>
              </div>

              <p className="mt-6 leading-7 text-slate-600">
                {t("contactDescription")}
              </p>

              <div className="mt-8 grid gap-5 sm:grid-cols-2">
                {/* Email */}
                <a
                  href={`mailto:${contact.email}`}
                  className="flex items-start gap-4 rounded-2xl border border-slate-200 p-5 transition hover:border-emerald-300 hover:bg-emerald-50"
                >
                  <div className="flex h-12 w-12 shrink-0 items-center justify-center rounded-xl bg-emerald-100 text-xl">
                    📧
                  </div>
                  <div className="min-w-0">
                    <p className="text-sm font-semibold text-slate-800">
                      {t("email")}
                    </p>
                    <p className="mt-1 break-all text-sm text-emerald-700">
                      {contact.email}
                    </p>
                  </div>
                </a>

                {/* Phone */}
                <a
                  href={phoneHref(contact.phone)}
                  className="flex items-start gap-4 rounded-2xl border border-slate-200 p-5 transition hover:border-emerald-300 hover:bg-emerald-50"
                >
                  <div className="flex h-12 w-12 shrink-0 items-center justify-center rounded-xl bg-emerald-100 text-xl">
                    📞
                  </div>
                  <div>
                    <p className="text-sm font-semibold text-slate-800">
                      {t("phone")}
                    </p>
                    <p className="mt-1 text-sm text-emerald-700">
                      {contact.phone}
                    </p>
                  </div>
                </a>

                {/* Website */}
                <a
                  href={contact.website}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="flex items-start gap-4 rounded-2xl border border-slate-200 p-5 transition hover:border-emerald-300 hover:bg-emerald-50"
                >
                  <div className="flex h-12 w-12 shrink-0 items-center justify-center rounded-xl bg-emerald-100 text-xl">
                    🌐
                  </div>
                  <div className="min-w-0">
                    <p className="text-sm font-semibold text-slate-800">
                      {t("website")}
                    </p>
                    <p className="mt-1 break-all text-sm text-emerald-700">
                      {websiteLabel(contact.website)}
                    </p>
                  </div>
                </a>

                {/* Location */}
                <div className="flex items-start gap-4 rounded-2xl border border-slate-200 p-5">
                  <div className="flex h-12 w-12 shrink-0 items-center justify-center rounded-xl bg-emerald-100 text-xl">
                    📍
                  </div>
                  <div>
                    <p className="text-sm font-semibold text-slate-800">
                      {t("location")}
                    </p>
                    <p className="mt-1 text-sm text-slate-600">{t("india")}</p>
                  </div>
                </div>
              </div>

              {/* When to contact */}
              <div className="mt-8 rounded-2xl bg-slate-50 p-5">
                <h3 className="font-semibold text-slate-800">
                  {t("whenTitle")}
                </h3>
                <ul className="mt-3 space-y-2 text-sm leading-6 text-slate-600">
                  {whenToContact.map((key) => (
                    <li key={key} className="flex items-start gap-2">
                      <span className="mt-1 text-emerald-600" aria-hidden="true">
                        •
                      </span>
                      {t(key)}
                    </li>
                  ))}
                </ul>
              </div>

              <div className="mt-6 rounded-xl border border-amber-200 bg-amber-50 p-4">
                <p className="text-sm leading-6 text-amber-800">
                  <strong>{t("emergencyLabel")}</strong> {t("emergencyText")}
                </p>
              </div>
            </div>
          </div>
        </section>
      </main>
    </>
  );
}
