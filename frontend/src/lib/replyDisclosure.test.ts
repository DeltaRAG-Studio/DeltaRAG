import { afterEach, expect, it } from "vitest";
import {
  assistantTimelineIdentity,
  disclosureKeysLinked,
  notePendingLiveReply,
  observeToolsDisclosure,
  readToolsSnapshot,
  resetReplyDisclosureForTests,
  syncDisclosureRoute,
  toggleToolsDisclosure,
  writeToolsSnapshot,
  type ToolsState,
  type ToolsStepInput,
} from "./replyDisclosure";

afterEach(() => resetReplyDisclosureForTests());

function sync(session: string, conversationId: string | null, userId: string | null, assistantId: string | null) {
  return syncDisclosureRoute({ session, conversationId, activeUserMessageId: userId, activeAssistantMessageId: assistantId });
}

function follow(prev: ToolsState | null, input: Omit<ToolsStepInput, "linked" | "restored">) {
  const result = observeToolsDisclosure(prev, {
    ...input,
    linked: Boolean(
      prev && prev.session === input.session && prev.messageId !== input.messageId && disclosureKeysLinked(input.session, prev.messageId, input.messageId),
    ),
    restored: readToolsSnapshot(input.session, input.messageId),
  });
  if (result.snapshot) writeToolsSnapshot(result.state.session, result.state.messageId, result.snapshot);
  return result.state;
}

it("opens watched tools on arrival, including already-finished calls, and leaves them open", () => {
  sync("c:k", "c", null, null);
  let state = follow(null, { session: "c:k", messageId: "a", toolCount: 0, watchedLive: true });
  state = follow(state, { session: "c:k", messageId: "a", toolCount: 1, watchedLive: true });
  state = follow(state, { session: "c:k", messageId: "a", toolCount: 2, watchedLive: true });
  state = follow(state, { session: "c:k", messageId: "a", toolCount: 2, watchedLive: false });
  expect(state).toMatchObject({ open: true, override: false });
});

it("opens a watched reply when the first rendered tool is already complete", () => {
  sync("c:k", "c", null, null);
  const state = follow(null, { session: "c:k", messageId: "persisted", toolCount: 1, watchedLive: true });
  expect(state.open).toBe(true);
  expect(readToolsSnapshot("c:k", "persisted")).toEqual({ open: true, override: false });
});

it("starts joined and historical timelines collapsed", () => {
  sync("c:k", "c", "user-existing", "asst");
  let mounted = follow(null, { session: "c:k", messageId: "asst", toolCount: 2, watchedLive: false });
  mounted = follow(mounted, { session: "c:k", messageId: "asst", toolCount: 3, watchedLive: false });
  let waiting = follow(null, { session: "c:k", messageId: "later", toolCount: 0, watchedLive: false });
  waiting = follow(waiting, { session: "c:k", messageId: "later", toolCount: 1, watchedLive: false });
  expect(mounted.open).toBe(false);
  expect(waiting.open).toBe(false);
});

it("keeps a manual close shut and a historical manual open expanded", () => {
  sync("c:k", "c", null, null);
  let live = follow(null, { session: "c:k", messageId: "a", toolCount: 0, watchedLive: true });
  live = follow(live, { session: "c:k", messageId: "a", toolCount: 1, watchedLive: true });
  const closed = toggleToolsDisclosure(live);
  writeToolsSnapshot(closed.state.session, closed.state.messageId, closed.snapshot);
  live = follow(closed.state, { session: "c:k", messageId: "a", toolCount: 2, watchedLive: false });
  expect(live).toMatchObject({ open: false, override: true });

  let historical = toggleToolsDisclosure(follow(null, { session: "c:k", messageId: "old", toolCount: 2, watchedLive: false })).state;
  historical = follow(historical, { session: "c:k", messageId: "old", toolCount: 2, watchedLive: false });
  expect(historical.open).toBe(true);
});

it("hands optimistic ids across persistence and ignores that cache in a new session or unrelated key", () => {
  sync("c:k1", "c", "u1", "tmp");
  let state = follow(null, { session: "c:k1", messageId: "tmp", toolCount: 0, watchedLive: true });
  state = follow(state, { session: "c:k1", messageId: "tmp", toolCount: 1, watchedLive: true });
  sync("c:k1", "c", "u1", "real");
  state = follow(state, { session: "c:k1", messageId: "real", toolCount: 1, watchedLive: true });
  expect(follow(null, { session: "c:k1", messageId: "real", toolCount: 1, watchedLive: false }).open).toBe(true);

  sync("c:k2", "c", "u1", "real");
  expect(follow(state, { session: "c:k2", messageId: "real", toolCount: 1, watchedLive: false }).open).toBe(false);

  sync("c:k1", "c", "u2", "tmp-b");
  let overridden = follow(null, { session: "c:k1", messageId: "tmp-b", toolCount: 0, watchedLive: true });
  overridden = follow(overridden, { session: "c:k1", messageId: "tmp-b", toolCount: 1, watchedLive: true });
  const toggled = toggleToolsDisclosure(overridden);
  writeToolsSnapshot("c:k1", toggled.state.messageId, toggled.snapshot);
  sync("c:k1", "c", "u2", "real-b");
  expect(follow(null, { session: "c:k1", messageId: "real-b", toolCount: 1, watchedLive: true })).toMatchObject({ open: false, override: true });

  sync("c:k", "c", "u", "tmp");
  let batched = follow(null, { session: "c:k", messageId: "tmp", toolCount: 0, watchedLive: true });
  sync("c:k", "c", "u", "real");
  batched = follow(batched, { session: "c:k", messageId: "real", toolCount: 1, watchedLive: true });
  expect(batched).toMatchObject({ open: true, messageId: "real" });
  writeToolsSnapshot("c:k", "real", { open: false, override: true });
  expect(follow(batched, { session: "c:k", messageId: "real", toolCount: 1, watchedLive: false }).open).toBe(true);
  expect(follow(batched, { session: "c:k", messageId: "other", toolCount: 4, watchedLive: false })).toMatchObject({ open: false, seenToolCount: 4 });
});

it("treats an in-progress stream as history on open, switch, revisit, and reload, but watches a fresh reply", () => {
  const joined = sync("c:open", "c", "user-old", "asst-old");
  expect(assistantTimelineIdentity("c", "asst-old", "user-old", "asst-old", joined)).toEqual({ key: "c:asst-old", watchedLive: false });
  const stayed = sync("c:open", "c", "user-new", "asst-new");
  expect(stayed.preexistingUserMessageId).toBe("user-old");
  expect(assistantTimelineIdentity("c", "asst-new", "user-new", "asst-new", stayed)).toEqual({ key: "c:live:user-new", watchedLive: true });
  expect(assistantTimelineIdentity("c", "asst-old", "user-new", "asst-new", stayed).watchedLive).toBe(false);
  expect(assistantTimelineIdentity("c", "tmp", "user-new", "tmp", stayed).key).toBe("c:live:user-new");
  expect(assistantTimelineIdentity("c", "real", "user-new", "real", stayed).key).toBe("c:live:user-new");

  notePendingLiveReply("c2", "user-created");
  sync("other:k", "other", "someone", "else");
  expect(assistantTimelineIdentity("c2", "tmp", "user-created", "tmp", sync("c2:direct", "c2", "user-created", "tmp")).watchedLive).toBe(true);
  expect(assistantTimelineIdentity("c2", "tmp", "user-created", "tmp", sync("c2:revisit", "c2", "user-created", "tmp")).watchedLive).toBe(false);
  expect(sync("c2:reload", "c2", "user-created", "real").preexistingUserMessageId).toBe("user-created");
});
