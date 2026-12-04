import { Check, ChevronDown, Loader2, RefreshCw, Search, Sparkles, X } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api } from "@/api/client";
import type { RemoteModelItem } from "@/api/types";
import { useI18n } from "@/i18n";
import { cn } from "@/lib/utils";

interface ModelComboboxProps {
  role: "embedding" | "reranker" | "llm";
  provider: string;
  baseUrl: string;
  apiKey?: string;
  adminToken?: string;
  value: string;
  onChange: (value: string) => void;
  fallbackModels?: string[];
  placeholder?: string;
  disabled?: boolean;
  className?: string;
}

const remoteModelCache = new Map<string, RemoteModelItem[]>();

export function ModelCombobox({
  role,
  provider,
  baseUrl,
  apiKey,
  adminToken,
  value,
  onChange,
  fallbackModels = [],
  placeholder,
  disabled = false,
  className,
}: ModelComboboxProps) {
  const { t } = useI18n();
  const containerRef = useRef<HTMLDivElement>(null);
  const searchInputRef = useRef<HTMLInputElement>(null);
  const [open, setOpen] = useState(false);
  const [searchQuery, setSearchQuery] = useState("");
  const [loading, setLoading] = useState(false);
  const [remoteModels, setRemoteModels] = useState<RemoteModelItem[]>([]);
  const [source, setSource] = useState<"idle" | "remote" | "fallback">("idle");
  const [highlighted, setHighlighted] = useState(0);

  const canFetch =
    !disabled &&
    provider !== "none" &&
    provider !== "mock" &&
    Boolean(baseUrl?.trim());

  const cacheKey = `${role}|${provider}|${baseUrl.trim()}`;

  const fetchNow = useCallback(
    async (force = false) => {
      if (!canFetch) {
        setRemoteModels([]);
        setSource("idle");
        return;
      }
      if (!force && remoteModelCache.has(cacheKey)) {
        const cached = remoteModelCache.get(cacheKey) || [];
        setRemoteModels(cached);
        setSource(cached.length > 0 ? "remote" : "fallback");
        return;
      }
      setLoading(true);
      try {
        const res = await api.fetchModels(
          {
            role,
            provider,
            base_url: baseUrl.trim(),
            api_key: apiKey?.trim() || undefined,
          },
          adminToken,
        );
        if (res.ok && res.models.length > 0) {
          remoteModelCache.set(cacheKey, res.models);
          setRemoteModels(res.models);
          setSource("remote");
        } else {
          setRemoteModels([]);
          setSource("fallback");
        }
      } catch {
        setRemoteModels([]);
        setSource("fallback");
      } finally {
        setLoading(false);
      }
    },
    [adminToken, apiKey, baseUrl, cacheKey, canFetch, provider, role],
  );

  // Automatically fetch GET /models when provider or baseUrl changes (debounced)
  useEffect(() => {
    if (!canFetch) {
      setRemoteModels([]);
      setSource("idle");
      return;
    }
    if (remoteModelCache.has(cacheKey)) {
      const cached = remoteModelCache.get(cacheKey) || [];
      setRemoteModels(cached);
      setSource(cached.length > 0 ? "remote" : "fallback");
      return;
    }
    const timer = window.setTimeout(() => {
      void fetchNow(false);
    }, 450);
    return () => window.clearTimeout(timer);
  }, [cacheKey, canFetch, fetchNow]);

  // Focus the popover search input smoothly when dropdown opens
  useEffect(() => {
    if (open) {
      setSearchQuery("");
      const id = window.setTimeout(() => searchInputRef.current?.focus(), 40);
      return () => window.clearTimeout(id);
    }
  }, [open]);

  // Close on outside click
  useEffect(() => {
    if (!open) return;
    const onPointerDown = (e: MouseEvent) => {
      if (containerRef.current && !containerRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    };
    document.addEventListener("mousedown", onPointerDown);
    return () => document.removeEventListener("mousedown", onPointerDown);
  }, [open]);

  // Merge remote fetched models + curated fallback models without duplicates
  const allOptions = useMemo(() => {
    const seen = new Set<string>();
    const list: { id: string; tag?: "remote" | "preset" }[] = [];
    for (const rm of remoteModels) {
      if (!seen.has(rm.id)) {
        seen.add(rm.id);
        list.push({ id: rm.id, tag: "remote" });
      }
    }
    for (const fb of fallbackModels) {
      if (fb && !seen.has(fb)) {
        seen.add(fb);
        list.push({ id: fb, tag: "preset" });
      }
    }
    return list;
  }, [fallbackModels, remoteModels]);

  // Filter strictly by the dedicated dropdown searchQuery (so opening shows all options immediately)
  const filtered = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    if (!q) return allOptions.slice(0, 100);
    const tokens = q.split(/\s+/).filter(Boolean);
    return allOptions
      .filter((o) => {
        const low = o.id.toLowerCase();
        return tokens.every((tk) => low.includes(tk));
      })
      .slice(0, 100);
  }, [allOptions, searchQuery]);

  useEffect(() => {
    setHighlighted(0);
  }, [searchQuery, open]);

  const selectModel = (modelId: string) => {
    onChange(modelId);
    setOpen(false);
  };

  return (
    <div ref={containerRef} className={cn("relative", className)}>
      <div className="relative flex items-center">
        <input
          type="text"
          value={value}
          disabled={disabled}
          placeholder={placeholder || t("settings.modelSearchPlaceholder")}
          onClick={() => !disabled && setOpen(true)}
          onChange={(e) => {
            onChange(e.target.value);
          }}
          className="flex h-8 w-full rounded-md border border-hairline bg-canvas pl-2.5 pr-16 font-mono text-[12.5px] text-fg placeholder:font-sans placeholder:text-fg-muted focus:border-hairline-strong focus:outline-none focus:ring-2 focus:ring-fg/10 disabled:opacity-50"
        />

        <div className="absolute right-1 flex items-center gap-0.5">
          {canFetch && (
            <button
              type="button"
              onClick={() => void fetchNow(true)}
              disabled={loading}
              title={t("settings.fetchModels")}
              className="flex h-6 w-6 items-center justify-center rounded text-fg-muted hover:bg-muted hover:text-fg transition-colors cursor-pointer disabled:opacity-40"
            >
              {loading ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <RefreshCw className="h-3 w-3" />
              )}
            </button>
          )}
          <button
            type="button"
            disabled={disabled}
            onClick={() => setOpen((v) => !v)}
            className="flex h-6 w-6 items-center justify-center rounded text-fg-muted hover:bg-muted hover:text-fg transition-colors cursor-pointer"
          >
            <ChevronDown
              className={cn(
                "h-3.5 w-3.5 transition-transform duration-150",
                open && "rotate-180",
              )}
            />
          </button>
        </div>
      </div>

      {/* Animated Popover with Dedicated Search Box */}
      <div
        className={cn(
          "absolute left-0 right-0 top-[calc(100%+4px)] z-50 origin-top rounded-xl border border-hairline-strong bg-elevated shadow-xl transition-all duration-150 ease-out",
          open
            ? "scale-y-100 opacity-100 pointer-events-auto"
            : "scale-y-95 opacity-0 pointer-events-none",
        )}
      >
        {/* Dedicated Search Bar inside Popover */}
        <div className="border-b border-hairline p-2">
          <div className="relative flex items-center">
            <Search className="pointer-events-none absolute left-2.5 h-3.5 w-3.5 text-fg-muted" />
            <input
              ref={searchInputRef}
              type="text"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "ArrowDown" && filtered.length > 0) {
                  e.preventDefault();
                  setHighlighted((h) => (h + 1) % filtered.length);
                } else if (e.key === "ArrowUp" && filtered.length > 0) {
                  e.preventDefault();
                  setHighlighted((h) => (h - 1 + filtered.length) % filtered.length);
                } else if (e.key === "Enter") {
                  e.preventDefault();
                  if (filtered[highlighted]) {
                    selectModel(filtered[highlighted].id);
                  } else if (searchQuery.trim()) {
                    selectModel(searchQuery.trim());
                  }
                } else if (e.key === "Escape") {
                  setOpen(false);
                }
              }}
              placeholder={t("settings.modelPopoverSearchPlaceholder")}
              className="h-7 w-full rounded-lg border border-hairline bg-canvas pl-8 pr-7 text-xs text-fg placeholder:text-fg-muted focus:border-hairline-strong focus:outline-none"
            />
            {searchQuery && (
              <button
                type="button"
                onClick={() => {
                  setSearchQuery("");
                  searchInputRef.current?.focus();
                }}
                className="absolute right-2 text-fg-muted hover:text-fg cursor-pointer"
              >
                <X className="h-3 w-3" />
              </button>
            )}
          </div>
          <div className="mt-1.5 flex items-center justify-between px-0.5 text-[10.5px] text-fg-muted">
            <span className="flex items-center gap-1">
              <Sparkles className="h-3 w-3" />
              {source === "remote"
                ? t("settings.modelsFetchedCount", { count: remoteModels.length })
                : loading
                  ? t("settings.fetchingModels")
                  : t("settings.modelsPresetList")}
            </span>
            {canFetch && !loading && (
              <button
                type="button"
                onClick={() => void fetchNow(true)}
                className="text-fg-secondary hover:text-fg cursor-pointer"
              >
                {t("settings.refreshModels")}
              </button>
            )}
          </div>
        </div>

        <div className="max-h-56 overflow-y-auto p-1">
          {filtered.length === 0 ? (
            <button
              type="button"
              onClick={() => {
                if (searchQuery.trim()) selectModel(searchQuery.trim());
              }}
              className="w-full rounded-md px-2.5 py-2 text-left text-xs text-fg-muted hover:bg-muted/70 hover:text-fg cursor-pointer"
            >
              {searchQuery.trim()
                ? t("settings.useCustomModel", { model: searchQuery.trim() })
                : t("settings.noModelsFound")}
            </button>
          ) : (
            filtered.map((opt, idx) => {
              const selected = opt.id === value;
              return (
                <button
                  key={opt.id}
                  type="button"
                  onMouseEnter={() => setHighlighted(idx)}
                  onMouseDown={(e) => {
                    e.preventDefault();
                    selectModel(opt.id);
                  }}
                  className={cn(
                    "flex w-full items-center justify-between gap-2 rounded-md px-2 py-1.5 text-left font-mono text-xs transition-colors cursor-pointer",
                    idx === highlighted ? "bg-muted text-fg" : "text-fg-secondary hover:bg-muted/70",
                  )}
                >
                  <span className="truncate">{opt.id}</span>
                  <span className="flex items-center gap-1.5 shrink-0">
                    {opt.tag === "remote" && (
                      <span className="rounded bg-delta-reused/12 px-1 py-0.5 font-sans text-[9.5px] text-delta-reused">
                        API
                      </span>
                    )}
                    {selected && <Check className="h-3.5 w-3.5 text-delta-reused" />}
                  </span>
                </button>
              );
            })
          )}
        </div>
      </div>
    </div>
  );
}
