import type { ComponentPropsWithoutRef } from "react";
import { cn } from "@/lib/utils";

type SwitchProps = Omit<ComponentPropsWithoutRef<"input">, "type" | "role" | "size"> & {
  size?: "sm" | "md";
};

export function Switch({ className, size = "md", ...props }: SwitchProps) {
  const isSm = size === "sm";
  return (
    <span
      className={cn(
        "relative inline-flex shrink-0 align-middle",
        isSm ? "h-4 w-7" : "h-5 w-9",
        className,
      )}
    >
      <input
        {...props}
        type="checkbox"
        role="switch"
        className="peer absolute inset-0 m-0 h-full w-full cursor-pointer opacity-0 disabled:cursor-not-allowed"
      />
      <span
        aria-hidden="true"
        className={cn(
          "switch-track pointer-events-none absolute inset-0 rounded-full border border-hairline-strong bg-muted/90 transition-colors duration-200",
          "peer-hover:bg-muted peer-checked:border-transparent peer-checked:bg-accent",
          "peer-focus-visible:ring-2 peer-focus-visible:ring-accent/40 peer-focus-visible:ring-offset-2 peer-focus-visible:ring-offset-canvas",
          "peer-disabled:opacity-45 motion-reduce:transition-none",
        )}
      />
      <span
        aria-hidden="true"
        className={cn(
          "pointer-events-none absolute start-[3px] top-[3px] rounded-full bg-white shadow-xs transition-transform duration-200 ease-[cubic-bezier(0.22,1,0.36,1)] dark:bg-neutral-200",
          "peer-checked:bg-accent-fg peer-disabled:opacity-45 motion-reduce:transition-none",
          isSm
            ? "h-2.5 w-2.5 peer-checked:translate-x-3"
            : "h-3.5 w-3.5 peer-checked:translate-x-4",
        )}
      />
    </span>
  );
}
