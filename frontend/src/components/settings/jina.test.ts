import { describe, expect, it } from "vitest";
import { canShareModelKey, JINA_BASE_URL, jinaModels, jinaSupportsVision } from "./jina";
import type { RoleDraft } from "./types";

describe("Jina model settings", () => {
  it("shares credentials only with compatible Jina endpoints", () => {
    const jina = { provider: "jina", base_url: JINA_BASE_URL } as RoleDraft;
    const chat = { ...jina, provider: "openai_compat" };
    expect(canShareModelKey(jina, { ...jina, base_url: "" })).toBe(true);
    expect(canShareModelKey(jina, { ...jina, base_url: "https://proxy.example/v1" })).toBe(false);
    expect(canShareModelKey(jina, chat)).toBe(false);
    expect(canShareModelKey(chat, jina)).toBe(false);
  });

  it("keeps native model choices and vision aligned with each role", () => {
    expect(jinaModels("llm")).toEqual([]);
    expect(jinaSupportsVision("embedding", "jina-embeddings-v4")).toBe(true);
    expect(jinaSupportsVision("embedding", "jina-embeddings-v3")).toBe(false);
    expect(jinaSupportsVision("reranker", "jina-reranker-m0")).toBe(true);
    expect(jinaSupportsVision("reranker", "jina-reranker-v3.5")).toBe(false);
  });
});
