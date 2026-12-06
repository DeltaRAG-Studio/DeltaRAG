import { Check } from "lucide-react";
import { cn } from "@/lib/utils";
import type { SelectOption } from "./OptionSelect";

interface OptionSelectListProps {
  listId: string;
  value: string;
  filtered: SelectOption[];
  highlighted: number;
  setHighlighted: (index: number) => void;
  choose: (option: SelectOption) => void;
  emptyLabel: string;
}

export function OptionSelectList({
  listId, value, filtered, highlighted, setHighlighted, choose, emptyLabel,
}: OptionSelectListProps) {
  return (
    <div id={listId} role="listbox" className="min-h-0 flex-1 overflow-y-auto p-1">
      {filtered.length === 0 ? (
        <p className="px-2.5 py-3 text-xs text-fg-muted">{emptyLabel}</p>
      ) : (
        filtered.map((option, index) => {
          const isSelected = option.value === value;
          return (
            <button
              key={`${option.value}-${index}`}
              type="button"
              role="option"
              aria-selected={isSelected}
              disabled={option.disabled}
              onMouseEnter={() => setHighlighted(index)}
              onClick={() => choose(option)}
              className={cn(
                "flex w-full items-start gap-2 rounded-md px-2 py-1.5 text-left transition-colors disabled:cursor-not-allowed disabled:opacity-40",
                index === highlighted ? "bg-muted text-fg" : "text-fg-secondary hover:bg-muted/70",
              )}
            >
              {option.icon ? <span className="mt-0.5 shrink-0">{option.icon}</span> : null}
              <span className="min-w-0 flex-1">
                <span className="block truncate text-[13px] text-fg">{option.label}</span>
                {option.description ? (
                  <span className="mt-0.5 block text-[11px] leading-snug text-fg-muted">
                    {option.description}
                  </span>
                ) : null}
              </span>
              {isSelected ? <Check className="mt-0.5 h-3.5 w-3.5 shrink-0 text-delta-reused" /> : null}
            </button>
          );
        })
      )}
    </div>
  );
}
