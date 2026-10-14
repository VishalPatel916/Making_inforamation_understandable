"use client";

import { useEffect, useState } from "react";
import { getContactInfo, type ContactInfo } from "./api";

// Shown until the backend responds (or if it is down). The real values are a
// backend setting — CONTACT_EMAIL / CONTACT_PHONE / CONTACT_WEBSITE in
// backend/.env — so the team can change them without code (FR-27q).
export const DEFAULT_CONTACT: ContactInfo = {
  name: "Blood Warriors",
  email: "contact@bloodwarriors.org",
  phone: "+91-9876543210",
  website: "https://bloodwarriors.org",
  description: "",
};

let cachedContact: ContactInfo | null = null;
let pendingContact: Promise<ContactInfo> | null = null;

export function useContactInfo(): ContactInfo {
  const [contact, setContact] = useState<ContactInfo>(
    cachedContact ?? DEFAULT_CONTACT,
  );

  useEffect(() => {
    if (cachedContact) return;

    let active = true;
    pendingContact ??= getContactInfo();
    pendingContact
      .then((info) => {
        cachedContact = info;
        if (active) setContact(info);
      })
      .catch(() => {
        // Keep the defaults; allow a retry on the next page.
        pendingContact = null;
      });

    return () => {
      active = false;
    };
  }, []);

  return contact;
}

export function phoneHref(phone: string): string {
  return `tel:${phone.replace(/[^\d+]/g, "")}`;
}

export function websiteLabel(website: string): string {
  return website.replace(/^https?:\/\//, "").replace(/\/$/, "");
}
