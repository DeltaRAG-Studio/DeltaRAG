export type CurrencyCode =
  | "USD"
  | "CNY"
  | "EUR"
  | "GBP"
  | "JPY"
  | "HKD"
  | "TWD"
  | "SGD"
  | "KRW"
  | "CAD"
  | "AUD";

export interface CurrencyMeta {
  code: CurrencyCode;
  symbol: string;
  labelZh: string;
  labelEn: string;
  zeroDecimal?: boolean;
}

export const CURRENCIES: CurrencyMeta[] = [
  { code: "CNY", symbol: "¥", labelZh: "人民币", labelEn: "Chinese Yuan" },
  { code: "USD", symbol: "$", labelZh: "美元", labelEn: "US Dollar" },
  { code: "EUR", symbol: "€", labelZh: "欧元", labelEn: "Euro" },
  { code: "GBP", symbol: "£", labelZh: "英镑", labelEn: "British Pound" },
  { code: "JPY", symbol: "¥", labelZh: "日元", labelEn: "Japanese Yen", zeroDecimal: true },
  { code: "HKD", symbol: "HK$", labelZh: "港币", labelEn: "Hong Kong Dollar" },
  { code: "TWD", symbol: "NT$", labelZh: "新台币", labelEn: "New Taiwan Dollar" },
  { code: "SGD", symbol: "S$", labelZh: "新加坡元", labelEn: "Singapore Dollar" },
  { code: "KRW", symbol: "₩", labelZh: "韩元", labelEn: "South Korean Won", zeroDecimal: true },
  { code: "CAD", symbol: "C$", labelZh: "加元", labelEn: "Canadian Dollar" },
  { code: "AUD", symbol: "A$", labelZh: "澳元", labelEn: "Australian Dollar" },
];

export const DEFAULT_FX_RATES: Record<CurrencyCode, number> = {
  USD: 1.0,
  CNY: 7.25,
  EUR: 0.92,
  GBP: 0.79,
  JPY: 154.0,
  HKD: 7.78,
  TWD: 32.5,
  SGD: 1.34,
  KRW: 1390.0,
  CAD: 1.39,
  AUD: 1.53,
};

const STORAGE_KEY = "deltarag-usage-currency";

export function isCurrencyCode(value: string): value is CurrencyCode {
  return CURRENCIES.some((c) => c.code === value);
}

export function getCurrencyMeta(code: CurrencyCode): CurrencyMeta {
  return CURRENCIES.find((c) => c.code === code) ?? CURRENCIES[1];
}

import type { Locale } from "@/i18n";

export function readStoredCurrency(locale: Locale): CurrencyCode {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (raw && isCurrencyCode(raw)) return raw;
  } catch {
    // Private browsing or SSR fallback.
  }
  if (locale === "zh") return "CNY";
  if (locale === "zh-TW") return "TWD";
  if (locale === "de" || locale === "fr" || locale === "es") return "EUR";
  if (locale === "ja") return "JPY";
  return "USD";
}

export function writeStoredCurrency(code: CurrencyCode): void {
  try {
    localStorage.setItem(STORAGE_KEY, code);
  } catch {
    // Ignore storage failures.
  }
}

export function fxRateFor(
  currency: CurrencyCode,
  fxRates?: Record<string, number>,
): number {
  const live = fxRates?.[currency];
  if (typeof live === "number" && Number.isFinite(live) && live > 0) return live;
  return DEFAULT_FX_RATES[currency] ?? 1.0;
}

export function convertFromUsd(
  usd: number,
  currency: CurrencyCode,
  fxRates?: Record<string, number>,
): number {
  return usd * fxRateFor(currency, fxRates);
}

export function formatMoney(
  usdAmount: number,
  currency: CurrencyCode,
  fxRates?: Record<string, number>,
  options?: { compact?: boolean },
): string {
  const meta = getCurrencyMeta(currency);
  const amount = convertFromUsd(Math.max(0, usdAmount || 0), currency, fxRates);
  if (amount === 0) {
    return `${meta.symbol}${meta.zeroDecimal ? "0" : "0.00"}`;
  }
  if (options?.compact) {
    if (amount >= 1_000_000) return `${meta.symbol}${(amount / 1_000_000).toFixed(2)}M`;
    if (amount >= 10_000) return `${meta.symbol}${(amount / 1_000).toFixed(1)}k`;
  }
  if (meta.zeroDecimal) {
    if (amount < 0.01) return `<${meta.symbol}0.01`;
    if (amount < 1) return `${meta.symbol}${amount.toFixed(2)}`;
    if (amount < 100) return `${meta.symbol}${amount.toFixed(1)}`;
    return `${meta.symbol}${Math.round(amount).toLocaleString()}`;
  }
  if (amount < 0.0001) return `<${meta.symbol}0.0001`;
  if (amount < 0.01) return `${meta.symbol}${amount.toFixed(4)}`;
  if (amount < 1) return `${meta.symbol}${amount.toFixed(3)}`;
  if (amount < 1000) return `${meta.symbol}${amount.toFixed(2)}`;
  return `${meta.symbol}${amount.toLocaleString(undefined, {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })}`;
}

export function formatUnitPricePerM(
  usdPerM: number | null | undefined,
  currency: CurrencyCode,
  fxRates?: Record<string, number>,
): string {
  if (usdPerM === null || usdPerM === undefined) return "—";
  const meta = getCurrencyMeta(currency);
  const amount = convertFromUsd(Math.max(0, usdPerM), currency, fxRates);
  if (amount === 0) return `${meta.symbol}0`;
  if (meta.zeroDecimal) {
    return amount < 10 ? `${meta.symbol}${amount.toFixed(1)}` : `${meta.symbol}${Math.round(amount)}`;
  }
  if (amount < 0.01) return `${meta.symbol}${amount.toFixed(4)}`;
  if (amount < 1) return `${meta.symbol}${amount.toFixed(3)}`;
  return `${meta.symbol}${amount.toFixed(2)}`;
}
