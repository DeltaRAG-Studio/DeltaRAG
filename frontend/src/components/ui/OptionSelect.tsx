import { ChevronDown, Search, X } from "lucide-react";
import { useEffect, useId, useLayoutEffect, useMemo, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { useI18n } from "@/i18n";
import { cn } from "@/lib/utils";
import { OptionSelectList } from "./OptionSelectList";
import { menuPosition, type MenuPosition } from "./optionSelectPosition";

export interface SelectOption {
  value: string;
  label: string;
  description?: string;
  icon?: ReactNode;
  disabled?: boolean;
}

interface OptionSelectProps {
  value: string;
  onValueChange: (value: string) => void;
  options: SelectOption[];
  placeholder?: string;
  disabled?: boolean;
  className?: string;
  id?: string;
  ariaLabel?: string;
  size?: "sm" | "md";
}

export function OptionSelect({
  value,
  onValueChange,
  options,
  placeholder,
  disabled = false,
  className,
  id,
  ariaLabel,
  size = "md",
}: OptionSelectProps) {
  const { t } = useI18n();
  const autoId = useId();
  const listId = `${id || autoId}-list`;
  const triggerRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const searchRef = useRef<HTMLInputElement>(null);
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [highlighted, setHighlighted] = useState(0);
  const [position, setPosition] = useState<MenuPosition | null>(null);

  const selected = options.find((option) => option.value === value);

  const filtered = useMemo(() => {
    const tokens = query.trim().toLowerCase().split(/\s+/).filter(Boolean);
    if (tokens.length === 0) return options;
    return options.filter((option) => {
      const haystack = `${option.label} ${option.description ?? ""} ${option.value}`.toLowerCase();
      return tokens.every((token) => haystack.includes(token));
    });
  }, [options, query]);

  const place = () => {
    if (triggerRef.current) setPosition(menuPosition(triggerRef.current));
  };

  useLayoutEffect(() => {
    if (!open) return;
    place();
  }, [open]);

  useEffect(() => {
    if (!open) return;
    setQuery("");
    setHighlighted(0);
    const focusTimer = window.setTimeout(() => searchRef.current?.focus(), 30);
    const onPointerDown = (event: PointerEvent) => {
      const target = event.target as Node;
      if (triggerRef.current?.contains(target) || menuRef.current?.contains(target)) return;
      setOpen(false);
    };
    const onReflow = () => place();
    document.addEventListener("pointerdown", onPointerDown);
    window.addEventListener("resize", onReflow);
    window.addEventListener("scroll", onReflow, true);
    return () => {
      window.clearTimeout(focusTimer);
      document.removeEventListener("pointerdown", onPointerDown);
      window.removeEventListener("resize", onReflow);
      window.removeEventListener("scroll", onReflow, true);
    };
  }, [open]);

  useEffect(() => {
    setHighlighted(0);
  }, [query]);

  const choose = (option: SelectOption) => {
    if (option.disabled) return;
    onValueChange(option.value);
    setOpen(false);
  };

  const onSearchKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.key === "ArrowDown" && filtered.length > 0) {
      event.preventDefault();
      setHighlighted((index) => (index + 1) % filtered.length);
    } else if (event.key === "ArrowUp" && filtered.length > 0) {
      event.preventDefault();
      setHighlighted((index) => (index - 1 + filtered.length) % filtered.length);
    } else if (event.key === "Enter") {
      event.preventDefault();
      const option = filtered[highlighted];
      if (option) choose(option);
    } else if (event.key === "Escape") {
      event.preventDefault();
      setOpen(false);
      triggerRef.current?.focus();
    }
  };

  return (
    <div className={cn("relative min-w-0", className)}>
      <button
        ref={triggerRef}
        id={id}
        type="button"
        disabled={disabled}
        aria-label={ariaLabel}
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-controls={listId}
        onClick={() => {
          if (!disabled) setOpen((current) => !current);
        }}
        className={cn(
          "flex w-full items-center gap-2 rounded-md border border-hairline bg-canvas px-2.5 text-left text-fg transition-colors hover:border-hairline-strong focus:border-hairline-strong focus:outline-none focus:ring-2 focus:ring-fg/10 disabled:cursor-not-allowed disabled:opacity-50",
          size === "sm" ? "h-7 text-xs" : "h-9 text-base sm:h-8 sm:text-[13px]",
        )}
      >
        {selected?.icon ? <span className="shrink-0">{selected.icon}</span> : null}
        <span className={cn("min-w-0 flex-1 truncate", !selected && "text-fg-muted")}>
          {selected?.label || placeholder || "—"}
        </span>
        <ChevronDown
          className={cn(
            "h-3.5 w-3.5 shrink-0 text-fg-muted transition-transform duration-150",
            open && "rotate-180",
          )}
        />
      </button>
      {open && position
        ? createPortal(
            <div
              ref={menuRef}
              className={cn("z-[80] flex flex-col overflow-hidden rounded-xl border border-hairline-strong bg-elevated shadow-xl", position.dialog ? "absolute" : "fixed")}
              style={{
                top: position.top,
                left: position.left,
                width: position.width,
                maxHeight: position.maxHeight,
                transform: position.openUp ? "translateY(-100%)" : undefined,
              }}
            >
              <div className="shrink-0 border-b border-hairline p-2">
                <div className="relative flex items-center">
                  <Search className="pointer-events-none absolute left-2.5 h-3.5 w-3.5 text-fg-muted" />
                  <input
                    ref={searchRef}
                    type="text"
                    value={query}
                    onChange={(event) => setQuery(event.target.value)}
                    onKeyDown={onSearchKeyDown}
                    placeholder={t("select.search")}
                    className="h-7 w-full rounded-lg border border-hairline bg-canvas pl-8 pr-7 text-xs text-fg placeholder:text-fg-muted focus:border-hairline-strong focus:outline-none"
                  />
                  {query ? (
                    <button
                      type="button"
                      onClick={() => {
                        setQuery("");
                        searchRef.current?.focus();
                      }}
                      className="absolute right-2 text-fg-muted hover:text-fg"
                    >
                      <X className="h-3 w-3" />
                    </button>
                  ) : null}
                </div>
              </div>
              <OptionSelectList
                listId={listId}
                value={value}
                filtered={filtered}
                highlighted={highlighted}
                setHighlighted={setHighlighted}
                choose={choose}
                emptyLabel={t("select.empty")}
              />
            </div>,
            position.dialog ?? document.body,
          )
        : null}
    </div>
  );
}
