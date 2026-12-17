import { MarkdownRenderer } from "@/components/chat/MarkdownRenderer";
import { cn } from "@/lib/utils";

const MARKDOWN_HINT =
  /(?:^|\n)\s{0,3}(?:#{1,6}\s|[-*+]\s|\d+\.\s)|\*\*|__|~~|`[^`\n]+`|\[[^\]]+\]\([^)]+\)|(?:^|\n)\$\$|(?:^|\s)\$[^$\n]+\$/;

export function looksLikeMarkdown(value: string): boolean {
  return MARKDOWN_HINT.test(value);
}

/** Render dialog and disclosure copy. Plain sentences stay text. */
export function DialogMarkdown({
  text,
  className,
  always = false,
}: {
  text: string;
  className?: string;
  always?: boolean;
}) {
  if (!always && !looksLikeMarkdown(text)) {
    return <span className={className}>{text}</span>;
  }
  return <MarkdownRenderer content={text} className={cn("dialog-markdown", className)} />;
}
