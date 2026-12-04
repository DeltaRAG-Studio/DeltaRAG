import { useCallback } from "react";
import { useWorkspaceStore, type LocalePreference } from "@/stores/workspaceStore";
import { messages, type Locale, type MessageKey } from "./messages";

export type { Locale, MessageKey, LocalePreference };

export function detectSystemLocale(): Locale {
  if (typeof navigator === "undefined") return "en";
  const langs = navigator.languages?.length ? navigator.languages : [navigator.language];
  for (const lang of langs) {
    if (lang && lang.toLowerCase().startsWith("zh")) {
      return "zh";
    }
  }
  return "en";
}

export function resolveLocale(pref: LocalePreference): Locale {
  return pref === "system" ? detectSystemLocale() : pref;
}

export function applyLocaleToDom(pref: LocalePreference) {
  const loc = resolveLocale(pref);
  document.documentElement.lang = loc === "zh" ? "zh-CN" : "en";
}

export function translate(
  locale: Locale,
  key: MessageKey,
  vars?: Record<string, string | number>,
): string {
  const raw: string = messages[locale][key] ?? messages.en[key] ?? key;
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
