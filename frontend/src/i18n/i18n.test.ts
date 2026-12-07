import { describe, expect, it, vi } from "vitest";
import { formatDateTime } from "@/lib/utils";
import { useWorkspaceStore } from "@/stores/workspaceStore";
import {
  ALL_MESSAGES,
  SUPPORTED_LOCALES,
  detectLocaleFromLanguages,
  toBcp47Locale,
  translate,
  type MessageKey,
} from "./index";

function extractVars(value: string): string[] {
  return [...value.matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort();
}

describe("i18n 7-locale coverage", () => {
  const enKeys = Object.keys(ALL_MESSAGES.en) as MessageKey[];

  it("includes zh, zh-TW, en, de, fr, es, ja with 100% key and placeholder parity", () => {
    expect(SUPPORTED_LOCALES).toEqual(["zh", "zh-TW", "en", "de", "fr", "es", "ja"]);

    for (const locale of SUPPORTED_LOCALES) {
      const table = ALL_MESSAGES[locale];
      const keys = Object.keys(table);
      expect(keys.length).toBe(enKeys.length);

      for (const key of enKeys) {
        const val = table[key];
        expect(typeof val).toBe("string");
        expect(val.length).toBeGreaterThan(0);
        expect(extractVars(val)).toEqual(extractVars(ALL_MESSAGES.en[key]));
      }
    }
  });

  it("detects browser languages accurately including Traditional Chinese and European locales", () => {
    expect(detectLocaleFromLanguages(["zh-TW", "en-US"])).toBe("zh-TW");
    expect(detectLocaleFromLanguages(["zh-Hant-HK"])).toBe("zh-TW");
    expect(detectLocaleFromLanguages(["zh-CN"])).toBe("zh");
    expect(detectLocaleFromLanguages(["de-DE"])).toBe("de");
    expect(detectLocaleFromLanguages(["fr-FR"])).toBe("fr");
    expect(detectLocaleFromLanguages(["es-MX"])).toBe("es");
    expect(detectLocaleFromLanguages(["ja-JP", "en-US"])).toBe("ja");
    expect(detectLocaleFromLanguages(["ja"])).toBe("ja");
    expect(detectLocaleFromLanguages(["en-US"])).toBe("en");
  });

  it("persists Japanese and formats dates with ja-JP", () => {
    const storage = new Map<string, string>();
    vi.stubGlobal("localStorage", {
      getItem: (key: string) => storage.get(key) ?? null,
      setItem: (key: string, value: string) => storage.set(key, value),
    });
    try {
      useWorkspaceStore.getState().setLocale("ja");
      expect(localStorage.getItem("deltarag-locale")).toBe("ja");
      expect(toBcp47Locale("ja")).toBe("ja-JP");
      expect(formatDateTime("2026-06-15T03:04:05.000Z")).toMatch(/月/);

      useWorkspaceStore.getState().setLocale("en");
      expect(localStorage.getItem("deltarag-locale")).toBe("en");
      expect(formatDateTime("2026-06-15T03:04:05.000Z")).toMatch(/Jun/);
    } finally {
      useWorkspaceStore.getState().setLocale("system");
      vi.unstubAllGlobals();
    }
  });

  it("interpolates variables across all locales", () => {
    for (const locale of SUPPORTED_LOCALES) {
      const rendered = translate(locale, "datasets.meta", { docs: 3, commits: 9 });
      expect(rendered).toContain("3");
      expect(rendered).toContain("9");
      expect(rendered).not.toContain("{docs}");
      expect(rendered).not.toContain("{commits}");
    }
  });
});
