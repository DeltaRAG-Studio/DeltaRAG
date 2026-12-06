import type { CSSProperties } from "react";
import { cn } from "@/lib/utils";

export function KnowledgeBaseAvatar({
  name,
  url,
  color,
  className,
  style,
  title,
}: {
  name: string;
  url?: string;
  color?: string;
  className?: string;
  style?: CSSProperties;
  title?: string;
}) {
  return (
    <span
      title={title || name}
      className={cn(
        "flex h-5 w-5 shrink-0 items-center justify-center overflow-hidden rounded-full text-[10px] font-semibold text-white",
        className,
      )}
      style={{ backgroundColor: color || "#27272a", ...style }}
    >
      {url ? <img src={url} alt="" className="h-5 w-5 object-cover" /> : name.slice(0, 1).toUpperCase()}
    </span>
  );
}
