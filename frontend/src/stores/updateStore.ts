import { create } from "zustand";
import { api } from "@/api/client";
import type { UpdateCheckResult } from "@/api/types";

const AUTO_CHECK_KEY = "deltarag-auto-update-check";
const LAST_CHECK_KEY = "deltarag-update-last-check";
const DISMISSED_KEY = "deltarag-update-dismissed";

/** One automatic probe per hour; manual checks always bypass the throttle. */
export const UPDATE_CHECK_INTERVAL_MS = 60 * 60 * 1000;
const THROTTLE_MS = UPDATE_CHECK_INTERVAL_MS - 5 * 60 * 1000;

function readBool(key: string, fallback: boolean): boolean {
  try {
    const raw = localStorage.getItem(key);
    if (raw === "true") return true;
    if (raw === "false") return false;
  } catch {
    // Storage can be unavailable in private mode; keep the default.
  }
  return fallback;
}

function writeValue(key: string, value: string): void {
  try {
    localStorage.setItem(key, value);
  } catch {
    // The toggle still works for this session.
  }
}

function readString(key: string): string {
  try {
    return localStorage.getItem(key) ?? "";
  } catch {
    return "";
  }
}

function readTimestamp(key: string): number | null {
  const raw = readString(key);
  if (!raw) return null;
  const parsed = Number(raw);
  return Number.isFinite(parsed) && parsed > 0 ? parsed : null;
}

/** Versions already surfaced as a toast in this tab, so a poll never nags twice. */
const notifiedThisSession = new Set<string>();

interface UpdateState {
  autoCheck: boolean;
  checking: boolean;
  lastCheckedAt: number | null;
  dismissedVersion: string;
  result: UpdateCheckResult | null;
  dialogOpen: boolean;
  setAutoCheck: (enabled: boolean) => void;
  setDialogOpen: (open: boolean) => void;
  dismissVersion: (version: string) => void;
  markNotified: (version: string) => void;
  shouldNotify: (result: UpdateCheckResult) => boolean;
  checkNow: (options?: { force?: boolean }) => Promise<UpdateCheckResult | null>;
}

export const useUpdateStore = create<UpdateState>((set, get) => ({
  autoCheck: readBool(AUTO_CHECK_KEY, true),
  checking: false,
  lastCheckedAt: readTimestamp(LAST_CHECK_KEY),
  dismissedVersion: readString(DISMISSED_KEY),
  result: null,
  dialogOpen: false,

  setAutoCheck: (enabled) => {
    writeValue(AUTO_CHECK_KEY, String(enabled));
    set({ autoCheck: enabled });
  },

  setDialogOpen: (open) => set({ dialogOpen: open }),

  dismissVersion: (version) => {
    writeValue(DISMISSED_KEY, version);
    set({ dismissedVersion: version });
  },

  markNotified: (version) => {
    notifiedThisSession.add(version);
  },

  shouldNotify: (result) => {
    const version = result.latest_version;
    if (!result.has_update || !version) return false;
    if (get().dismissedVersion === version) return false;
    return !notifiedThisSession.has(version);
  },

  checkNow: async ({ force = false } = {}) => {
    const state = get();
    if (state.checking) return state.result;
    const now = Date.now();
    if (!force && state.lastCheckedAt && now - state.lastCheckedAt < THROTTLE_MS) {
      return state.result;
    }
    set({ checking: true });
    try {
      const result = await api.checkUpdate();
      const checkedAt = Date.now();
      writeValue(LAST_CHECK_KEY, String(checkedAt));
      set({ result, lastCheckedAt: checkedAt, checking: false });
      return result;
    } catch {
      // A failed probe must not flip the UI into an error state on its own; the
      // About page keeps its manual check for diagnostics.
      set({ checking: false });
      return null;
    }
  },
}));
