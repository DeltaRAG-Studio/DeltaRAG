import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "./client";

afterEach(() => vi.unstubAllGlobals());

describe("text search historical directory weighting", () => {
  it.each([undefined, false, true])("preserves the historical_tree_boost override %s", async (override) => {
    const fetchMock = vi.fn(async (_url: string, _init: RequestInit) =>
      new Response("{}", { status: 200 }),
    );
    vi.stubGlobal("fetch", fetchMock);

    await api.search("handbook", {
      query: "prior requirements",
      temporal_mode: "point_in_time",
      latency_mode: "accurate",
      historical_tree_boost: override,
    });

    const [, init] = fetchMock.mock.calls[0];
    const body = JSON.parse(String(init.body));
    if (override === undefined) {
      expect(body).not.toHaveProperty("historical_tree_boost");
    } else {
      expect(body).toHaveProperty("historical_tree_boost", override);
    }
  });
});

describe("routed retrieval", () => {
  it("sends a single-document diff and the separate outline opt-in to the routed endpoint", async () => {
    const fetchMock = vi.fn(async (_url: string, _init: RequestInit) =>
      new Response("{}", { status: 200 }),
    );
    vi.stubGlobal("fetch", fetchMock);
    const base = {
      query: "",
      latency_mode: "accurate",
      fusion_mode: "potas",
      tree_boost_enabled: true,
      at_time: null,
      at_tx_time: null,
      top_k: 5,
    } as const;
    await api.retrieve("team docs", { ...base, temporal_mode: "timeline_diff", lineage_id: "document-id" });
    await api.retrieve("team docs", { ...base, query: "policy", temporal_mode: "latest", outline_rerank: true });

    const [url, diff] = fetchMock.mock.calls[0];
    expect(url).toBe("/api/v1/collections/team%20docs/retrieve");
    expect(JSON.parse(String(diff.body))).toMatchObject({
      query: "", temporal_mode: "timeline_diff", lineage_id: "document-id",
    });
    expect(JSON.parse(String(fetchMock.mock.calls[1][1].body))).toMatchObject({ outline_rerank: true });
  });
});

it("inherits platform fusion and keeps document scope on normal and routed searches", async () => {
  const fetchMock = vi.fn(async (_url: string, _init: RequestInit) => new Response("{}", { status: 200 }));
  vi.stubGlobal("fetch", fetchMock);
  const query = {
    query: "Section 2", temporal_mode: "latest", latency_mode: "accurate", tree_boost_enabled: true,
    at_time: null, at_tx_time: null, top_k: 1,
  } as const;
  await api.search("notes", { ...query, lineage_ids: ["doc"] });
  await api.retrieve("notes", { ...query, lineage_id: "doc", intent_routing: true, merge_evidence: true });
  const bodies = fetchMock.mock.calls.map(([, init]) => JSON.parse(String(init.body)));
  expect(bodies[0].lineage_ids).toEqual(["doc"]);
  expect(bodies[1]).toMatchObject({ lineage_id: "doc", intent_routing: true, merge_evidence: true });
  for (const body of bodies) expect(body).not.toHaveProperty("fusion_mode");
});
