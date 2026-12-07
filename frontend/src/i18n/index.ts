import { useCallback } from "react";
import { useWorkspaceStore, type LocalePreference } from "@/stores/workspaceStore";
import { de } from "./locales/de";
import { es } from "./locales/es";
import { fr } from "./locales/fr";
import { ja } from "./locales/ja";
import { zhTW } from "./locales/zh-TW";
import { messages, type MessageKey } from "./messages";

export const SUPPORTED_LOCALES = ["zh", "zh-TW", "en", "de", "fr", "es", "ja"] as const;
export type Locale = (typeof SUPPORTED_LOCALES)[number];
export type { MessageKey, LocalePreference };

export const LOCALE_META: Record<
  Locale,
  { label: string; shortLabel: string; bcp47: string }
> = {
  zh: { label: "简体中文", shortLabel: "简中", bcp47: "zh-CN" },
  "zh-TW": { label: "繁體中文", shortLabel: "繁中", bcp47: "zh-TW" },
  en: { label: "English", shortLabel: "EN", bcp47: "en-US" },
  de: { label: "Deutsch", shortLabel: "DE", bcp47: "de-DE" },
  fr: { label: "Français", shortLabel: "FR", bcp47: "fr-FR" },
  es: { label: "Español", shortLabel: "ES", bcp47: "es-ES" },
  ja: { label: "日本語", shortLabel: "JA", bcp47: "ja-JP" },
};

export const ALL_MESSAGES: Record<Locale, Record<MessageKey, string>> = {
  zh: messages.zh,
  "zh-TW": zhTW,
  en: messages.en,
  de,
  fr,
  es,
  ja,
};

export function isZhLocale(locale: Locale): boolean {
  return locale === "zh" || locale === "zh-TW";
}

export function toBcp47Locale(locale: Locale): string {
  return LOCALE_META[locale].bcp47;
}

export function detectLocaleFromLanguages(langs: readonly (string | undefined)[]): Locale {
  for (const raw of langs) {
    if (!raw) continue;
    const lang = raw.toLowerCase();
    if (
      lang.startsWith("zh-tw") ||
      lang.startsWith("zh-hk") ||
      lang.startsWith("zh-mo") ||
      lang.includes("hant")
    ) {
      return "zh-TW";
    }
    if (lang.startsWith("zh")) return "zh";
    if (lang.startsWith("de")) return "de";
    if (lang.startsWith("fr")) return "fr";
    if (lang.startsWith("es")) return "es";
    if (lang.startsWith("ja")) return "ja";
    if (lang.startsWith("en")) return "en";
  }
  return "en";
}

export function detectSystemLocale(): Locale {
  if (typeof navigator === "undefined") return "en";
  const langs = navigator.languages?.length ? navigator.languages : [navigator.language];
  return detectLocaleFromLanguages(langs);
}

export function resolveLocale(pref: LocalePreference): Locale {
  return pref === "system" ? detectSystemLocale() : pref;
}

export function applyLocaleToDom(pref: LocalePreference) {
  const loc = resolveLocale(pref);
  document.documentElement.lang = LOCALE_META[loc].bcp47;
}

export function translate(
  locale: Locale,
  key: MessageKey,
  vars?: Record<string, string | number>,
): string {
  const table = ALL_MESSAGES[locale] ?? ALL_MESSAGES.en;
  const raw: string = table[key] ?? ALL_MESSAGES.en[key] ?? key;
  if (!vars) return raw;
  return raw.replace(/\{(\w+)\}/g, (_, k: string) =>
    vars[k] !== undefined ? String(vars[k]) : `{${k}}`,
  );
}

export function useI18n() {
  const localePref = useWorkspaceStore((s) => s.locale);
  const setLocale = useWorkspaceStore((s) => s.setLocale);
  const locale = resolveLocale(localePref);

  const t = useCallback(
    (key: MessageKey, vars?: Record<string, string | number>) => translate(locale, key, vars),
    [locale],
  );

  return { locale, localePref, setLocale, t };
}
