import { describe, expect, it } from "vitest";
import { SUPPORTED_LOCALES } from "@/i18n";
import { researchCopy, researchCopyKeys } from "@/components/benchmark/researchCopy";
import { sha256Hex } from "@/components/benchmark/researchDownload";

describe("research panel copy", () => {
  it("covers all seven locales with the same keys", () => {
    expect(SUPPORTED_LOCALES).toHaveLength(7);
    for (const locale of SUPPORTED_LOCALES) {
      const table = researchCopy(locale);
      expect(Object.keys(table).sort()).toEqual([...researchCopyKeys].sort());
      for (const key of researchCopyKeys) expect(table[key].trim().length).toBeGreaterThan(0);
    }
  });
});

describe("research report digest", () => {
  it("matches the SHA-256 of abc", async () => {
    expect(await sha256Hex(new TextEncoder().encode("abc"))).toBe(
      "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad",
    );
  });
});
