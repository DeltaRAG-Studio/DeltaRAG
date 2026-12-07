import { clsx, type ClassValue } from "clsx";
import { twMerge } from "tailwind-merge";
import { toBcp47Locale } from "@/i18n";
import { useWorkspaceStore } from "@/stores/workspaceStore";

function activeDateLocale(): string | undefined {
  const pref = useWorkspaceStore.getState().locale;
  return pref === "system" ? undefined : toBcp47Locale(pref);
}

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export function formatMs(ms: number): string {
  if (ms < 1000) return `${Math.round(ms)} ms`;
  return `${(ms / 1000).toFixed(2)} s`;
}

export function formatPercent(ratio: number): string {
  return `${(ratio * 100).toFixed(1)}%`;
}

export function shortHash(hash: string | null | undefined, len = 8): string {
  if (!hash) return "—";
  return hash.slice(0, len);
}

export function formatDateTime(iso: string | number, style: "compact" | "full" = "compact"): string {
  try {
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return String(iso);
    if (style === "full") return d.toLocaleString(activeDateLocale());
    return d.toLocaleString(activeDateLocale(), {
      month: "short",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
      hour12: false,
    });
  } catch {
    return String(iso);
  }
}

export function formatTime(value: string | number): string {
  try {
    const d = new Date(value);
    if (Number.isNaN(d.getTime())) return "";
    return d.toLocaleTimeString(activeDateLocale(), {
      hour: "2-digit",
      minute: "2-digit",
    });
  } catch {
    return "";
  }
}

/**
 * Clipboard copy helper with non-HTTPS fallback so it never throws an unhandled rejection.
 */
export async function copyToClipboard(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    // Fall through to execCommand fallback
  }
  try {
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    ta.style.pointerEvents = "none";
    document.body.appendChild(ta);
    ta.focus();
    ta.select();
    const ok = document.execCommand("copy");
    document.body.removeChild(ta);
    return ok;
  } catch {
    return false;
  }
}
