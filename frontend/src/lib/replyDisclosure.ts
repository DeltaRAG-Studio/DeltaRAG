// Watched replies auto-open tools once and leave them open after the answer.
// A new view session (revisit, /chat/id, switch, reload) starts collapsed.

export interface ToolsSnapshot {
  open: boolean;
  override: boolean;
}

export interface ToolsState extends ToolsSnapshot {
  session: string;
  messageId: string;
  seenToolCount: number;
}

export interface ToolsStepInput {
  session: string;
  messageId: string;
  toolCount: number;
  watchedLive: boolean;
  linked: boolean;
  restored: ToolsSnapshot | null;
}

export interface DisclosureRoute {
  session: string;
  preexistingUserMessageId: string | null;
}

export interface DisclosureSyncInput {
  session: string;
  conversationId: string | null;
  activeUserMessageId: string | null;
  activeAssistantMessageId: string | null;
}

interface DisclosureCache {
  session: string;
  parent: Map<string, string>;
  snaps: Map<string, ToolsSnapshot>;
  route: DisclosureRoute;
  link: { userId: string; assistantId: string } | null;
}

let cache: DisclosureCache | null = null;
let pendingLive: { conversationId: string; userMessageId: string } | null = null;

export function resetReplyDisclosureForTests() {
  cache = null;
  pendingLive = null;
}

/** Set before the stream store notifies, so the first render of a sent reply is watched. */
export function notePendingLiveReply(conversationId: string, userMessageId: string) {
  pendingLive = { conversationId, userMessageId };
}

export function syncDisclosureRoute(input: DisclosureSyncInput): DisclosureRoute {
  const pendingId = pendingLive?.conversationId === input.conversationId ? pendingLive.userMessageId : null;
  if (!cache || cache.session !== input.session) {
    const adopted = input.activeUserMessageId !== null && input.activeUserMessageId === pendingId;
    cache = {
      session: input.session,
      parent: new Map(),
      snaps: new Map(),
      route: {
        session: input.session,
        preexistingUserMessageId: adopted ? null : input.activeUserMessageId,
      },
      link: null,
    };
  }
  if (pendingId && pendingId === input.activeUserMessageId) pendingLive = null;
  const userId = input.activeUserMessageId;
  const assistantId = input.activeAssistantMessageId;
  if (userId && assistantId) {
    const previous = cache.link;
    if (previous && previous.userId === userId && previous.assistantId !== assistantId) {
      linkDisclosureKeys(input.session, previous.assistantId, assistantId);
    }
    cache.link = { userId, assistantId };
  } else if (!userId) {
    cache.link = null;
  }
  return cache.route;
}

function rootOf(id: string) {
  let cur = id;
  const seen = new Set<string>();
  while (cache!.parent.has(cur) && !seen.has(cur)) {
    seen.add(cur);
    const next = cache!.parent.get(cur)!;
    if (next === cur) break;
    cur = next;
  }
  return cur;
}

export function linkDisclosureKeys(session: string, fromId: string, toId: string) {
  if (!cache || cache.session !== session || fromId === toId) return;
  const fromRoot = rootOf(fromId);
  const toRoot = rootOf(toId);
  if (fromRoot === toRoot) return;
  cache.parent.set(fromRoot, toRoot);
  const fromSnap = cache.snaps.get(fromRoot);
  const toSnap = cache.snaps.get(toRoot);
  if (fromSnap && !toSnap) cache.snaps.set(toRoot, fromSnap);
  else if (fromSnap && toSnap) {
    cache.snaps.set(toRoot, fromSnap.override ? fromSnap : toSnap.override ? toSnap : { open: fromSnap.open || toSnap.open, override: false });
  }
  cache.snaps.delete(fromRoot);
}

export function readToolsSnapshot(session: string, messageId: string): ToolsSnapshot | null {
  if (!cache || cache.session !== session) return null;
  return cache.snaps.get(rootOf(messageId)) ?? null;
}

export function writeToolsSnapshot(session: string, messageId: string, snapshot: ToolsSnapshot) {
  if (!cache || cache.session !== session) return;
  cache.snaps.set(rootOf(messageId), snapshot);
}

export function disclosureKeysLinked(session: string, fromId: string, toId: string) {
  if (fromId === toId) return true;
  if (!cache || cache.session !== session) return false;
  return rootOf(fromId) === rootOf(toId);
}

export function assistantTimelineIdentity(
  conversationId: string,
  messageId: string,
  activeUserMessageId: string | null,
  activeAssistantMessageId: string | null,
  route: DisclosureRoute,
) {
  const watchedLive = Boolean(
    activeUserMessageId &&
      activeAssistantMessageId &&
      messageId === activeAssistantMessageId &&
      activeUserMessageId !== route.preexistingUserMessageId,
  );
  return {
    watchedLive,
    key: watchedLive ? `${conversationId}:live:${activeUserMessageId}` : `${conversationId}:${messageId}`,
  };
}

export function sameToolsState(a: ToolsState, b: ToolsState) {
  return a.session === b.session && a.messageId === b.messageId && a.open === b.open && a.override === b.override && a.seenToolCount === b.seenToolCount;
}

/** A watched reply can receive its first tool and result in one render. */
export function observeToolsDisclosure(prev: ToolsState | null, input: ToolsStepInput): { state: ToolsState; snapshot: ToolsSnapshot | null } {
  if (!prev || prev.session !== input.session || prev.messageId !== input.messageId) {
    if (prev && prev.session === input.session && input.linked) {
      return observeToolsDisclosure({ ...prev, messageId: input.messageId }, { ...input, linked: false });
    }
    const open = input.restored?.open ?? (input.watchedLive && input.toolCount > 0);
    return {
      state: {
        session: input.session,
        messageId: input.messageId,
        open,
        override: input.restored?.override ?? false,
        seenToolCount: input.toolCount,
      },
      snapshot: open && !input.restored ? { open, override: false } : null,
    };
  }
  const open = prev.seenToolCount === 0 && input.toolCount > 0 && input.watchedLive && !prev.override ? true : prev.open;
  return {
    state: { ...prev, open, seenToolCount: input.toolCount },
    snapshot: open === prev.open ? null : { open, override: prev.override },
  };
}

export function toggleToolsDisclosure(prev: ToolsState) {
  const state = { ...prev, open: !prev.open, override: true };
  return { state, snapshot: { open: state.open, override: true } };
}
