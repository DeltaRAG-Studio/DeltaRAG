import { QueryClient } from "@tanstack/react-query";
import { afterEach, expect, it, vi } from "vitest";
import { useChatStreamStore } from "./chatStreamStore";

afterEach(() => {
  vi.unstubAllGlobals();
  useChatStreamStore.setState(useChatStreamStore.getInitialState(), true);
});

it("applies split SSE events, records tool results, and closes the stream", async () => {
  const events = [
    { type: "thinking", delta: "Checking" },
    { type: "tool_call", id: "tool", name: "search_latest" },
    { type: "tool_result", id: "tool", result: { ok: true, latency_ms: 12 } },
    { type: "content", delta: "Found " },
    { type: "content", delta: "the policy." },
    { type: "follow_ups", questions: ["Open the policy?", ""] },
  ];
  const encoder = new TextEncoder();
  const data = events.map((event) => `data: ${JSON.stringify(event)}\n\n`).join("");
  const body = new ReadableStream({
    start(controller) {
      controller.enqueue(encoder.encode(data.slice(0, 20)));
      controller.enqueue(encoder.encode(data.slice(20)));
      controller.close();
    },
  });
  const fetchStream = vi.fn().mockResolvedValue(new Response(body));
  vi.stubGlobal("fetch", fetchStream);
  vi.stubGlobal("window", {
    location: { pathname: "/chat" },
    requestAnimationFrame: vi.fn().mockReturnValue(1),
    cancelAnimationFrame: vi.fn(),
  });
  const queryClient = new QueryClient();
  const invalidate = vi.spyOn(queryClient, "invalidateQueries");

  await useChatStreamStore.getState().startStream({
    conversationId: "conv-a",
    conversationTitle: "Policy",
    collectionName: "default",
    message: "Find the policy",
    model: "mock",
    reasoningEffort: "medium",
    enabledTools: ["search_latest"],
    enabledSkills: [],
    files: [],
    saveToKb: false,
    queryClient,
    toastLabels: { replyReadyTitle: "", replyReadyDesc: "", viewNow: "" },
  });

  expect(fetchStream).toHaveBeenCalledWith(
    "/api/v1/chat/conversations/conv-a/stream",
    expect.objectContaining({ method: "POST", body: expect.any(FormData) }),
  );
  expect(useChatStreamStore.getState().activeCount).toBe(0);
  expect(useChatStreamStore.getState().streams["conv-a"]).toMatchObject({
    isStreaming: false,
    thinkingStartedAt: null,
    finishedAt: expect.any(Number),
    followUps: ["Open the policy?"],
    assistantMsg: {
      thinking: "Checking",
      content: "Found the policy.",
      tool_calls: [{ id: "tool", status: "done", latency_ms: 12 }],
    },
  });
  expect(invalidate).toHaveBeenCalledWith({ queryKey: ["chat-messages", "conv-a"] });
  useChatStreamStore.getState().clearCompletedStream("conv-a");
  expect(useChatStreamStore.getState().streams).toEqual({});
});
