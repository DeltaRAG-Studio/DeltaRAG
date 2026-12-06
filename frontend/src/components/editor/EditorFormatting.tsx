import { useEditorState, type Editor } from "@tiptap/react";
import {
  Bold, Code2, Heading1, Heading2, Heading3, Italic, Link2, List, ListOrdered,
  Minus, Quote, Redo2, Strikethrough, Undo2, Unlink,
} from "lucide-react";
import { useState, type ReactNode } from "react";
import {
  Button,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  Input,
} from "@/components/ui/primitives";
import { useI18n } from "@/i18n";
import { cn } from "@/lib/utils";

export function ToolButton({
  active,
  disabled,
  label,
  onClick,
  children,
}: {
  active?: boolean;
  disabled?: boolean;
  label: string;
  onClick: () => void;
  children: ReactNode;
}) {
  return (
    <button
      type="button"
      aria-label={label}
      title={label}
      aria-pressed={active}
      disabled={disabled}
      onMouseDown={(event) => event.preventDefault()}
      onClick={onClick}
      className={cn(
        "inline-flex h-7 w-7 cursor-pointer items-center justify-center rounded-md text-fg-secondary transition-colors hover:bg-muted hover:text-fg disabled:cursor-not-allowed disabled:opacity-40",
        active && "bg-card text-fg shadow-2xs ring-1 ring-hairline",
      )}
    >
      {children}
    </button>
  );
}

export function EditorFormatting({ editor, editable }: { editor: Editor | null; editable: boolean }) {
  const { t, locale } = useI18n();
  const zh = locale === "zh";
  const [linkOpen, setLinkOpen] = useState(false);
  const [linkHref, setLinkHref] = useState("https://");
  const [hasExistingLink, setHasExistingLink] = useState(false);

  useEditorState({
    editor,
    selector: ({ editor: current }) => [
      ...["bold", "italic", "strike", "bulletList", "orderedList", "blockquote", "codeBlock", "link"].map(
        (mark) => current?.isActive(mark),
      ),
      ...[1, 2, 3].map((level) => current?.isActive("heading", { level })),
      current?.can().undo(), current?.can().redo(),
    ],
  });

  const openLinkDialog = () => {
    if (!editor) return;
    const previous = editor.getAttributes("link").href as string | undefined;
    setHasExistingLink(Boolean(previous));
    setLinkHref(previous ?? "https://");
    setLinkOpen(true);
  };

  const applyLink = (href: string) => {
    if (!editor) return;
    const trimmed = href.trim();
    if (!trimmed) {
      editor.chain().focus().extendMarkRange("link").unsetLink().run();
    } else {
      editor.chain().focus().extendMarkRange("link").setLink({ href: trimmed }).run();
    }
    setLinkOpen(false);
  };

  return (
    <>
      <ToolButton label="Undo" disabled={!editor?.can().undo()} onClick={() => editor?.chain().focus().undo().run()}>
        <Undo2 className="h-3.5 w-3.5" />
      </ToolButton>
      <ToolButton label="Redo" disabled={!editor?.can().redo()} onClick={() => editor?.chain().focus().redo().run()}>
        <Redo2 className="h-3.5 w-3.5" />
      </ToolButton>

      <span className="mx-1 h-4 w-px bg-hairline" />

      {[1, 2, 3].map((level) => {
        const Icon = level === 1 ? Heading1 : level === 2 ? Heading2 : Heading3;
        return (
          <ToolButton
            key={level}
            label={`H${level}`}
            disabled={!editable}
            active={editor?.isActive("heading", { level })}
            onClick={() => editor?.chain().focus().toggleHeading({ level: level as 1 | 2 | 3 }).run()}
          >
            <Icon className="h-3.5 w-3.5" />
          </ToolButton>
        );
      })}

      <span className="mx-1 h-4 w-px bg-hairline" />

      <ToolButton
        label={t("editor.bold")}
        disabled={!editable}
        onClick={() => editor?.chain().focus().toggleBold().run()}
        active={editor?.isActive("bold")}
      >
        <Bold className="h-3.5 w-3.5" />
      </ToolButton>
      <ToolButton
        label="Italic"
        disabled={!editable}
        onClick={() => editor?.chain().focus().toggleItalic().run()}
        active={editor?.isActive("italic")}
      >
        <Italic className="h-3.5 w-3.5" />
      </ToolButton>
      <ToolButton
        label="Strikethrough"
        disabled={!editable}
        onClick={() => editor?.chain().focus().toggleStrike().run()}
        active={editor?.isActive("strike")}
      >
        <Strikethrough className="h-3.5 w-3.5" />
      </ToolButton>

      <span className="mx-1 h-4 w-px bg-hairline" />

      <ToolButton
        label={t("editor.bulletList")}
        disabled={!editable}
        active={editor?.isActive("bulletList")}
        onClick={() => editor?.chain().focus().toggleBulletList().run()}
      >
        <List className="h-3.5 w-3.5" />
      </ToolButton>
      <ToolButton
        label={t("editor.orderedList")}
        disabled={!editable}
        active={editor?.isActive("orderedList")}
        onClick={() => editor?.chain().focus().toggleOrderedList().run()}
      >
        <ListOrdered className="h-3.5 w-3.5" />
      </ToolButton>
      <ToolButton
        label="Blockquote"
        disabled={!editable}
        active={editor?.isActive("blockquote")}
        onClick={() => editor?.chain().focus().toggleBlockquote().run()}
      >
        <Quote className="h-3.5 w-3.5" />
      </ToolButton>
      <ToolButton
        label="Code block"
        disabled={!editable}
        active={editor?.isActive("codeBlock")}
        onClick={() => editor?.chain().focus().toggleCodeBlock().run()}
      >
        <Code2 className="h-3.5 w-3.5" />
      </ToolButton>

      <span className="mx-1 h-4 w-px bg-hairline" />

      <ToolButton label={zh ? "插入链接" : "Link"} disabled={!editable} active={editor?.isActive("link")} onClick={openLinkDialog}>
        <Link2 className="h-3.5 w-3.5" />
      </ToolButton>
      <ToolButton label={t("editor.divider")} disabled={!editable} onClick={() => editor?.chain().focus().setHorizontalRule().run()}>
        <Minus className="h-3.5 w-3.5" />
      </ToolButton>

      <Dialog open={linkOpen} onOpenChange={setLinkOpen}>
        <DialogContent className="max-w-md rounded-2xl">
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2">
              <Link2 className="h-4 w-4 text-fg-muted" />
              {hasExistingLink ? (zh ? "编辑链接" : "Edit link") : (zh ? "插入链接" : "Insert link")}
            </DialogTitle>
            <DialogDescription>
              {zh ? "输入目标链接地址，留空将移除当前选中文字的链接。" : "Enter the target URL. Leave blank to remove the link."}
            </DialogDescription>
          </DialogHeader>
          <form
            className="space-y-4"
            onSubmit={(event) => {
              event.preventDefault();
              applyLink(linkHref);
            }}
          >
            <label className="block space-y-1.5">
              <span className="text-[11px] font-medium text-fg-secondary">URL</span>
              <Input
                autoFocus
                type="url"
                placeholder="https://example.com"
                value={linkHref}
                onChange={(event) => setLinkHref(event.target.value)}
              />
            </label>
            <div className="flex items-center justify-between gap-2">
              <div>
                {hasExistingLink && (
                  <Button
                    type="button"
                    variant="danger"
                    size="sm"
                    onClick={() => applyLink("")}
                  >
                    <Unlink className="h-3.5 w-3.5" />
                    {zh ? "移除链接" : "Remove"}
                  </Button>
                )}
              </div>
              <div className="flex items-center gap-2">
                <Button type="button" variant="ghost" size="sm" onClick={() => setLinkOpen(false)}>
                  {t("shell.cancel")}
                </Button>
                <Button type="submit" variant="primary" size="sm">
                  {t("settings.save")}
                </Button>
              </div>
            </div>
          </form>
        </DialogContent>
      </Dialog>
    </>
  );
}
