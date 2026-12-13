import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderToStaticMarkup } from "react-dom/server";
import { expect, it, vi } from "vitest";
import { LabTab } from "./LabTab";

const auth = vi.hoisted(() => ({ currentUser: { role: "admin" }, initialized: true, demoMode: false }));
vi.mock("@/stores/authStore", () => ({ DEFAULT_LOGIN_PRISM_STAGE: true, useAuthStore: () => auth }));
vi.mock("@/i18n", () => ({ useI18n: () => ({ t: (key: string) => key }) }));
vi.mock("@/api/client", () => ({ api: {} }));

it.each([true, false])("shows saved Exp 10 settings with demoMode=%s", (demo) => {
  auth.demoMode = demo;
  const client = new QueryClient();
  client.setQueryData(["lab"], { lab: { exact_identifier_retrieval: true } });
  const html = renderToStaticMarkup(
    <QueryClientProvider client={client}><LabTab settingsQueryKey={["lab"]} /></QueryClientProvider>,
  );
  for (const key of ["historical_evidence_warnings", "clause_evidence_selection", "snapshot_citation_binding", "exact_identifier_retrieval", "structural_recall_rescue", "adaptive_reranking", "search_model_cache", "intent_routing_default", "adaptive_outline_rerank", "cost_aware_ingest", "term_dependencies", "auto_index_maintenance", "adaptive_tree_weight", "exact_query_bypass", "reuse_leaf_vectors"]) {
    const input = html.match(/<input[^>]*>/g)?.find(tag => tag.includes(`aria-label="lab.${key}"`));
    expect(input).toBeDefined();
    expect(input?.includes(" disabled=")).toBe(demo);
    expect(input?.includes(" checked=")).toBe(key === "exact_identifier_retrieval" || key === "search_model_cache");
  }
  client.clear();
});
