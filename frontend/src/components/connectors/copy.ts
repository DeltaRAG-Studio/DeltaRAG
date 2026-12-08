import { useCallback } from "react";
import { useI18n, type Locale } from "@/i18n";
import { en, zh } from "./copyLocalesA";
import { ja, zhTW } from "./copyLocalesB";
import { de, es, fr } from "./copyLocalesC";

export type ConnectorCopyKey = keyof typeof en;
export type ConnectorText = (key: ConnectorCopyKey, vars?: Record<string, string | number>) => string;

export const CONNECTOR_COPY: Record<Locale, Record<ConnectorCopyKey, string>> = {
  en,
  zh,
  "zh-TW": zhTW,
  de,
  fr,
  es,
  ja,
};

export function connectorText(
  locale: Locale,
  key: ConnectorCopyKey,
  vars?: Record<string, string | number>,
): string {
  const table = CONNECTOR_COPY[locale] ?? CONNECTOR_COPY.en;
  const raw = table[key] ?? CONNECTOR_COPY.en[key];
  if (!vars) return raw;
  return raw.replace(/\{(\w+)\}/g, (_, name: string) => (vars[name] !== undefined ? String(vars[name]) : `{${name}}`));
}

export function useConnectorText(): ConnectorText {
  const { locale } = useI18n();
  return useCallback((key, vars) => connectorText(locale, key, vars), [locale]);
}
