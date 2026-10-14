"use client";

import Link from "next/link";
import { useLanguage } from "./components/LanguageProvider";
import LanguageSelector from "./components/LanguageSelector";
import SiteHeader from "./components/SiteHeader";
import type { TranslationKey } from "./lib/i18n";

const journeys: {
  number: string;
  title: TranslationKey;
  description: TranslationKey;
  features: TranslationKey[];
  href: string;
  buttonText: TranslationKey;
  icon: string;
}[] = [
  {
    number: "01",
    title: "journey1Title",
    description: "journey1Desc",
    features: ["journey1F1", "journey1F2", "journey1F3"],
    href: "/my-information",
    buttonText: "journey1Button",
    icon: "📄",
  },
  {
    number: "02",
    title: "journey2Title",
    description: "journey2Desc",
    features: ["journey2F1", "journey2F2", "journey2F3"],
    href: "/platform",
    buttonText: "journey2Button",
    icon: "💬",
  },
];

export default function Home() {
  const { t } = useLanguage();

  return (
    <>
      <SiteHeader showBack={false} />

      <main className="flex-1 bg-[#f8fafc] text-slate-800">
        {/* Hero section */}
        <section className="px-6 pb-12 pt-16 text-center sm:pb-16 sm:pt-24">
          <div className="mx-auto max-w-3xl">
            <span className="inline-flex items-center gap-2 rounded-full border border-emerald-100 bg-white px-4 py-2 text-sm font-medium text-emerald-700 shadow-sm">
              <span className="h-2 w-2 rounded-full bg-emerald-500" />
              {t("heroPill")}
            </span>

            <h1 className="mt-7 text-4xl font-bold leading-tight tracking-tight text-slate-900 sm:text-5xl lg:text-6xl">
              {t("heroTitle1")}
              <span className="block text-emerald-600">{t("heroTitle2")}</span>
            </h1>

            <p className="mx-auto mt-6 max-w-2xl text-base leading-8 text-slate-600 sm:text-lg">
              {t("heroText")}
            </p>

            <p className="mt-5 text-sm font-medium text-slate-500">
              {t("heroChoose")}
            </p>
          </div>
        </section>

        {/* Featured Hackathon 1 Banner: Blood Requests & Action Cards */}
        <section className="mx-auto max-w-6xl px-6 pb-10">
          <div className="rounded-3xl border-2 border-red-200 bg-gradient-to-br from-white via-red-50/30 to-red-100/20 p-8 sm:p-10 shadow-sm flex flex-col md:flex-row items-start md:items-center justify-between gap-6">
            <div className="space-y-3 max-w-2xl">
              <span className="inline-flex items-center gap-2 rounded-full border border-red-200 bg-red-100/80 px-3.5 py-1 text-xs font-bold text-red-800">
                <span className="h-2 w-2 rounded-full bg-red-600 animate-pulse" />
                Hackathon 1 Core Deliverable
              </span>
              <h2 className="text-2xl sm:text-3xl font-extrabold text-slate-900 tracking-tight">
                Blood Request Understanding & Action Cards
              </h2>
              <p className="text-sm sm:text-base text-slate-600 leading-relaxed">
                Parse informal WhatsApp requests, doctor slips, and hospital OPD cards into the structured{" "}
                <code className="text-xs bg-red-100/60 text-red-900 font-mono px-1 py-0.5 rounded">patient_side.csv</code>{" "}
                schema. Detect missing info, generate bot follow-up questions, and produce multilingual Action Cards in English, Hindi, and Telugu.
              </p>
            </div>

            <Link
              href="/blood-requests"
              className="shrink-0 flex items-center gap-2 rounded-2xl bg-red-600 px-6 py-4 text-sm font-bold text-white shadow-md hover:bg-red-700 transition"
            >
              <span>🩸 Open Blood Request Portal</span>
              <span aria-hidden="true">→</span>
            </Link>
          </div>
        </section>

        {/* Journey cards */}
        <section
          className="mx-auto max-w-6xl px-6 pb-20"
          aria-label={t("heroChoose")}
        >
          <div className="grid gap-7 md:grid-cols-2">
            {journeys.map((journey) => (
              <article
                key={journey.number}
                className="flex flex-col rounded-3xl border border-slate-200 bg-white p-7 shadow-sm transition duration-200 hover:-translate-y-1 hover:border-emerald-200 hover:shadow-lg sm:p-9"
              >
                <div className="flex items-center justify-between">
                  <div className="flex h-14 w-14 items-center justify-center rounded-2xl bg-emerald-50 text-3xl">
                    {journey.icon}
                  </div>

                  <span className="text-sm font-semibold tracking-widest text-slate-400">
                    {journey.number}
                  </span>
                </div>

                <h2 className="mt-7 text-2xl font-bold text-slate-900">
                  {t(journey.title)}
                </h2>

                <p className="mt-4 min-h-20 leading-7 text-slate-600">
                  {t(journey.description)}
                </p>

                <ul className="mt-6 space-y-3">
                  {journey.features.map((feature) => (
                    <li
                      key={feature}
                      className="flex items-start gap-3 text-sm text-slate-700"
                    >
                      <span
                        className="mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-emerald-100 text-xs font-bold text-emerald-700"
                        aria-hidden="true"
                      >
                        ✓
                      </span>

                      {t(feature)}
                    </li>
                  ))}
                </ul>

                <div className="mt-auto pt-8">
                  <Link
                    href={journey.href}
                    className="flex min-h-14 w-full items-center justify-center gap-2 rounded-xl bg-emerald-600 px-5 py-3 text-center text-base font-semibold text-white transition hover:bg-emerald-700 focus:outline-none focus:ring-4 focus:ring-emerald-200"
                  >
                    {t(journey.buttonText)}
                    <span aria-hidden="true">→</span>
                  </Link>
                </div>
              </article>
            ))}
          </div>

          {/* Language choice (FR-28) */}
          <div className="mt-10 flex flex-col items-center gap-4 rounded-2xl border border-slate-200 bg-white px-6 py-5 text-center">
            <p className="text-sm font-semibold text-slate-800">
              {t("langBoxTitle")}
            </p>

            <LanguageSelector />

            <p className="text-xs text-slate-500">{t("langBoxHint")}</p>
          </div>
        </section>
      </main>
    </>
  );
}
