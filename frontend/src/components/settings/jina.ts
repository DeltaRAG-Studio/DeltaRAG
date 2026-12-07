import type { RoleDraft, RoleKey } from "./types";
import { detectDashScopeRegion, isDashScopeEndpoint } from "./dashscope";

const JINA_MODELS = {
  embedding: ["jina-embeddings-v4", "jina-embeddings-v3"],
  reranker: [
    "jina-reranker-m0", "jina-reranker-v3.5", "jina-reranker-v3", "jina-reranker-v2-base-multilingual",
  ],
  llm: [],
};

export const JINA_BASE_URL = "https://api.jina.ai/v1";

export function jinaModels(role: RoleKey): string[] {
  return JINA_MODELS[role];
}

export function jinaSupportsVision(role: RoleKey, model: string): boolean {
  return Boolean(JINA_MODELS[role][0] && model.split("/").at(-1)?.toLowerCase() === JINA_MODELS[role][0]);
}

export function canShareModelKey(source: RoleDraft, target: RoleDraft): boolean {
  if (["deepseek", "ollama", "mock", "none"].includes(target.provider)) return false;
  if (source.provider === "jina" || target.provider === "jina") {
    return source.provider === target.provider &&
      (source.base_url.trim() || JINA_BASE_URL).replace(/\/+$/, "") ===
      (target.base_url.trim() || JINA_BASE_URL).replace(/\/+$/, "");
  }
  const sourceDash = isDashScopeEndpoint(source.provider, source.base_url);
  const targetDash = isDashScopeEndpoint(target.provider, target.base_url);
  if (sourceDash && targetDash) {
    return detectDashScopeRegion(source.base_url) === detectDashScopeRegion(target.base_url);
  }
  return true;
}
