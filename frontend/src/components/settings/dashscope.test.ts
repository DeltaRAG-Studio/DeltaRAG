import { describe, expect, it } from "vitest";
import {
  DASHSCOPE_CN_COMPAT_URL,
  DASHSCOPE_CN_NATIVE_URL,
  DASHSCOPE_INTL_COMPAT_URL,
  DASHSCOPE_INTL_NATIVE_URL,
  dashscopeBaseUrl,
  detectDashScopeRegion,
  isDashScopeEndpoint,
} from "./dashscope";
import { canShareModelKey } from "./jina";
import type { RoleDraft } from "./types";

function makeDraft(overrides: Partial<RoleDraft>): RoleDraft {
  return {
    provider: "dashscope",
    model: "qwen3-vl-embedding",
    default_model: "",
    extra_models: [],
    base_url: DASHSCOPE_CN_NATIVE_URL,
    api_key: "",
    clear_api_key: false,
    dimensions: 1024,
    supports_vision: true,
    batch_size: 8,
    top_n_candidates: 8,
    timeout_seconds: 60,
    ...overrides,
  };
}

describe("dashscope region helpers", () => {
  it("distinguishes China Mainland and International endpoints", () => {
    expect(detectDashScopeRegion(DASHSCOPE_CN_NATIVE_URL)).toBe("cn");
    expect(detectDashScopeRegion(DASHSCOPE_CN_COMPAT_URL)).toBe("cn");
    expect(detectDashScopeRegion(DASHSCOPE_INTL_NATIVE_URL)).toBe("intl");
    expect(detectDashScopeRegion(DASHSCOPE_INTL_COMPAT_URL)).toBe("intl");
  });

  it("computes role-appropriate base URLs per region", () => {
    expect(dashscopeBaseUrl("embedding", "cn")).toBe(DASHSCOPE_CN_NATIVE_URL);
    expect(dashscopeBaseUrl("reranker", "cn")).toBe(DASHSCOPE_CN_NATIVE_URL);
    expect(dashscopeBaseUrl("llm", "cn")).toBe(DASHSCOPE_CN_COMPAT_URL);
    expect(dashscopeBaseUrl("embedding", "intl")).toBe(DASHSCOPE_INTL_NATIVE_URL);
    expect(dashscopeBaseUrl("reranker", "intl")).toBe(DASHSCOPE_INTL_NATIVE_URL);
    expect(dashscopeBaseUrl("llm", "intl")).toBe(DASHSCOPE_INTL_COMPAT_URL);
  });

  it("detects DashScope endpoints for both native and compatible providers", () => {
    expect(isDashScopeEndpoint("dashscope", "")).toBe(true);
    expect(isDashScopeEndpoint("openai_compat", DASHSCOPE_INTL_COMPAT_URL)).toBe(true);
    expect(isDashScopeEndpoint("openai_compat", "https://api.openai.com/v1")).toBe(false);
  });

  it("prevents sharing API keys across China Mainland and International hosts", () => {
    const cnEmbed = makeDraft({ base_url: DASHSCOPE_CN_NATIVE_URL });
    const cnLlm = makeDraft({ provider: "openai_compat", base_url: DASHSCOPE_CN_COMPAT_URL });
    const intlLlm = makeDraft({ provider: "openai_compat", base_url: DASHSCOPE_INTL_COMPAT_URL });
    const intlEmbed = makeDraft({ base_url: DASHSCOPE_INTL_NATIVE_URL });

    expect(canShareModelKey(cnEmbed, cnLlm)).toBe(true);
    expect(canShareModelKey(intlEmbed, intlLlm)).toBe(true);
    expect(canShareModelKey(cnEmbed, intlLlm)).toBe(false);
    expect(canShareModelKey(intlEmbed, cnLlm)).toBe(false);
  });
});
