import { type Editor, useEditorState } from "@tiptap/react";
import { ListTree, PanelLeftClose } from "lucide-react";
import { Badge, Button } from "@/components/ui/primitives";
import { useI18n } from "@/i18n";
import { cn } from "@/lib/utils";

export function EditorOutline({
  editor,
  onCollapse,
}: {
  editor: Editor;
  onCollapse: () => void;
}) {
  const { t, locale } = useI18n();
  const zh = locale === "zh";
  const headings = useEditorState({
    editor,
    selector: ({ editor: current }) => {
      const rows: { position: number; level: number; title: string }[] = [];
      current.state.doc.descendants((node, position) => {
        if (node.type.name === "heading" && node.textContent.trim()) {
          rows.push({ position: position + 1, level: Number(node.attrs.level), title: node.textContent });
        }
      });
      return rows;
    },
  });

  return (
    <nav
      aria-label={t("editor.outline")}
      className="flex min-w-0 flex-col overflow-hidden rounded-xl border border-hairline bg-card lg:h-full lg:min-h-0"
    >
      <div className="flex shrink-0 items-center justify-between gap-2 border-b border-hairline bg-sidebar/40 px-3 py-2">
        <span className="flex min-w-0 items-center gap-1.5 text-xs font-semibold text-fg">
          <ListTree className="h-3.5 w-3.5 shrink-0 text-fg-muted" />
          <span className="truncate">{t("editor.outline")}</span>
          {headings.length > 0 && (
            <Badge className="px-1.5 py-0 font-mono text-[10px] tabular-nums">
              {headings.length}
            </Badge>
          )}
        </span>
        <Button
          type="button"
          variant="ghost"
          size="icon"
          className="h-6 w-6 shrink-0"
          aria-label={zh ? "收起目录" : "Collapse outline"}
          title={zh ? "收起目录" : "Collapse outline"}
          onClick={onCollapse}
        >
          <PanelLeftClose className="h-3.5 w-3.5" />
        </Button>
      </div>

      <div className="max-h-56 flex-1 space-y-0.5 overflow-y-auto px-2 py-2 lg:max-h-none">
        {headings.length === 0 ? (
          <p className="px-2 py-3 text-[11.5px] leading-relaxed text-fg-muted">
            {t("editor.outlineEmpty")}
          </p>
        ) : (
          headings.map(({ position, level, title }) => (
            <button
              type="button"
              key={position}
              title={title}
              onClick={() => editor.chain().focus().setTextSelection(position).scrollIntoView().run()}
              style={{ paddingInlineStart: 8 + Math.min(3, level - 1) * 10 }}
              className={cn(
                "block w-full cursor-pointer truncate rounded-md py-1.5 pr-2 text-start text-xs transition-colors hover:bg-muted/80 hover:text-fg",
                level === 1 ? "font-medium text-fg" : "text-fg-secondary",
              )}
            >
              {title}
            </button>
          ))
        )}
      </div>
    </nav>
  );
}
