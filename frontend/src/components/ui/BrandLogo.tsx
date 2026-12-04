import { cn } from "@/lib/utils";

interface BrandLogoProps {
  className?: string;
  alt?: string;
}

/**
 * Official DeltaRAG brand emblem (`/deltarag-logo.svg`).
 * Automatically inverts ink color (`#000` -> `#fff`) when dark theme is active.
 */
export function BrandLogo({ className, alt = "DeltaRAG" }: BrandLogoProps) {
  return (
    <img
      src="/deltarag-logo.svg"
      alt={alt}
      draggable={false}
      className={cn(
        "select-none object-contain transition-[filter] duration-200 dark:invert",
        className,
      )}
    />
  );
}
