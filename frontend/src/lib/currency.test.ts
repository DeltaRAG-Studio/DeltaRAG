import { describe, expect, it } from "vitest";
import { formatMoney, formatUnitPricePerM, readStoredCurrency } from "./currency";

describe("currency formatting", () => {
  const rates = { USD: 1, CNY: 7.25, JPY: 154, EUR: 0.92 };

  it("converts USD into mainstream currencies with appropriate precision", () => {
    expect(formatMoney(0, "USD", rates)).toBe("$0.00");
    expect(formatMoney(0, "JPY", rates)).toBe("¥0");
    expect(formatMoney(1.5, "CNY", rates)).toBe("¥10.88");
    expect(formatMoney(0.0005, "USD", rates)).toBe("$0.0005");
    expect(formatMoney(0.00001, "USD", rates)).toBe("<$0.0001");
    expect(formatMoney(2, "JPY", rates)).toBe("¥308");
  });

  it("formats unit prices per 1M tokens", () => {
    expect(formatUnitPricePerM(null, "USD", rates)).toBe("—");
    expect(formatUnitPricePerM(0, "CNY", rates)).toBe("¥0");
    expect(formatUnitPricePerM(0.27, "CNY", rates)).toBe("¥1.96");
    expect(formatUnitPricePerM(0.07, "USD", rates)).toBe("$0.070");
  });

  it("selects sensible default currency per locale", () => {
    expect(readStoredCurrency("zh")).toBe("CNY");
    expect(readStoredCurrency("zh-TW")).toBe("TWD");
    expect(readStoredCurrency("de")).toBe("EUR");
    expect(readStoredCurrency("fr")).toBe("EUR");
    expect(readStoredCurrency("es")).toBe("EUR");
    expect(readStoredCurrency("ja")).toBe("JPY");
    expect(readStoredCurrency("en")).toBe("USD");
  });
});
