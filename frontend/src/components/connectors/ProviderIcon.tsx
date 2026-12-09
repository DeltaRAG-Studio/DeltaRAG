import confluence from "@/assets/providers/confluence.svg";
import feishu from "@/assets/providers/feishu.png";
import github from "@/assets/providers/github.svg";
import googledrive from "@/assets/providers/googledrive.svg";
import microsoft from "@/assets/providers/microsoft.svg";
import notion from "@/assets/providers/notion.svg";
import { cn } from "@/lib/utils";

const MARKS: Record<string, { src: string; mono: boolean }> = {
  github: { src: github, mono: true },
  google_drive: { src: googledrive, mono: true },
  microsoft_graph: { src: microsoft, mono: true },
  notion: { src: notion, mono: true },
  feishu: { src: feishu, mono: false },
  confluence: { src: confluence, mono: true },
};

export function ProviderIcon({ id, className }: { id: string; className?: string }) {
  const mark = MARKS[id];
  if (!mark) return null;
  return (
    <img
      src={mark.src}
      alt=""
      className={cn("h-4 w-4 shrink-0 object-contain", mark.mono && "dark:invert", className)}
    />
  );
}
