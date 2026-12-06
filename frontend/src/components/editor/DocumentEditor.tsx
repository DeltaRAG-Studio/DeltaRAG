import * as DropdownMenu from "@radix-ui/react-dropdown-menu";
import Placeholder from "@tiptap/extension-placeholder";
import { EditorContent, useEditor, type Editor } from "@tiptap/react";
import StarterKit from "@tiptap/starter-kit";
import {
  Bold,
  Code2,
  Heading1,
  Heading2,
  Heading3,
  Italic,
  Link2,
  List,
  ListOrdered,
  Loader2,
  Quote,
  Redo2,
  Sparkles,
  Strikethrough,
  Undo2,
  Wand2,
} from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";
import { toast } from "sonner";
import { api } from "@/api/client";
import { Button, Dialog, DialogContent, DialogHeader, DialogTitle, Textarea } from "@/components/ui/primitives";
import { useI18n, type MessageKey } from "@/i18n";
import { markdownToHtml, tiptapToMarkdown } from "@/lib/editorMarkdown";
import { cn } from "@/lib/utils";

interface DocumentEditorProps {
  initialContent: string;
  editable: boolean;
  onChange?: (markdown: string, characters: number) => void;
  onReady?: (editor: Editor) => void;
}

const AI_ACTIONS: Array<{ id: "improve" | "expand" | "shorten" | "continue" | "outline" | "summarize" | "translate" | "tone"; key: MessageKey }> = [
  { id: "improve", key: "editor.aiImprove" },
  { id: "expand", key: "editor.aiExpand" },
  { id: "shorten", key: "editor.aiShorten" },
  { id: "continue", key: "editor.aiContinue" },
  { id: "outline", key: "editor.aiOutline" },
  { id: "summarize", key: "editor.aiSummarize" },
  { id: "translate", key: "editor.aiTranslate" },
  { id: "tone", key: "editor.aiTone" },
];

function ToolButton({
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
        "inline-flex h-7 w-7 items-center justify-center rounded-md text-fg-secondary transition-colors hover:bg-muted hover:text-fg disabled:opacity-40",
        active && "bg-muted text-fg",
      )}
    >
      {children}
    </button>
  );
}

export function DocumentEditor({ initialContent, editable, onChange, onReady }: DocumentEditorProps) {
  const { locale, t } = useI18n();
  const [aiBusy, setAiBusy] = useState<string | null>(null);
  const [customOpen, setCustomOpen] = useState(false);
  const [customPrompt, setCustomPrompt] = useState("");
  const [customBusy, setCustomBusy] = useState(false);

  const editor = useEditor({
    immediatelyRender: false,
    editable,
    extensions: [
      StarterKit.configure({
        heading: { levels: [1, 2, 3] },
        link: { openOnClick: false, autolink: true },
      }),
      Placeholder.configure({ placeholder: t("editor.placeholder") }),
    ],
    content: markdownToHtml(initialContent),
    editorProps: {
      attributes: {
        class:
          "prose-deltarag min-h-[420px] max-w-none px-1 py-3 text-[14px] leading-relaxed text-fg focus:outline-none",
      },
    },
    onUpdate: ({ editor: instance }) => {
      onChange?.(tiptapToMarkdown(instance.getJSON()), instance.getText().length);
    },
  });

  useEffect(() => {
    if (!editor) return;
    editor.setEditable(editable);
  }, [editor, editable]);

  useEffect(() => {
    if (!editor) return;
    onReady?.(editor);
  }, [editor, onReady]);

  const setLink = () => {
    if (!editor) return;
    const previous = editor.getAttributes("link").href as string | undefined;
    const href = window.prompt("https://", previous ?? "https://");
    if (href === null) return;
    if (!href.trim()) {
      editor.chain().focus().extendMarkRange("link").unsetLink().run();
      return;
    }
    editor.chain().focus().extendMarkRange("link").setLink({ href: href.trim() }).run();
  };

  const runAi = async (
    action: (typeof AI_ACTIONS)[number]["id"] | "custom",
    instruction = "",
  ) => {
    if (!editor) return;
    const { from, to, empty } = editor.state.selection;
    const selected = empty ? editor.getText() : editor.state.doc.textBetween(from, to, "\n\n");
    if (!selected.trim()) {
      toast.error(t("editor.aiNeedText"));
      return;
    }
    const busyKey = action === "custom" ? "custom" : action;
    setAiBusy(busyKey);
    try {
      const result = await api.assistEditor({
        action,
        text: selected,
        instruction,
        locale,
      });
      const html = markdownToHtml(result.text);
      if (empty) {
        editor.commands.setContent(html);
      } else {
        editor.chain().focus().deleteRange({ from, to }).insertContent(html).run();
      }
      toast.success(t("editor.aiDone"));
    } catch (err) {
      toast.error(err instanceof Error ? err.message : String(err));
    } finally {
      setAiBusy(null);
      setCustomBusy(false);
    }
  };

  return (
    <div className="overflow-hidden rounded-2xl border border-hairline bg-card">
      <div className="flex flex-wrap items-center gap-1 border-b border-hairline px-2 py-1.5">
        <ToolButton
          label={t("editor.aiImprove")}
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
        <span className="mx-1 h-5 w-px bg-hairline" />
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
        <span className="mx-1 h-5 w-px bg-hairline" />
        <ToolButton
          label={t("editor.aiOutline")}
          disabled={!editable}
          active={editor?.isActive("bulletList")}
          onClick={() => editor?.chain().focus().toggleBulletList().run()}
        >
          <List className="h-3.5 w-3.5" />
        </ToolButton>
        <ToolButton
          label={t("editor.aiSummarize")}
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
        <ToolButton label="Link" disabled={!editable} active={editor?.isActive("link")} onClick={setLink}>
          <Link2 className="h-3.5 w-3.5" />
        </ToolButton>
        <span className="mx-1 h-5 w-px bg-hairline" />
        <ToolButton label="Undo" disabled={!editor?.can().undo()} onClick={() => editor?.chain().focus().undo().run()}>
          <Undo2 className="h-3.5 w-3.5" />
        </ToolButton>
        <ToolButton label="Redo" disabled={!editor?.can().redo()} onClick={() => editor?.chain().focus().redo().run()}>
          <Redo2 className="h-3.5 w-3.5" />
        </ToolButton>

        <div className="ml-auto flex items-center gap-1.5">
          <DropdownMenu.Root>
            <DropdownMenu.Trigger asChild>
              <Button type="button" variant="secondary" size="sm" disabled={!editable || aiBusy !== null}>
                {aiBusy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Wand2 className="h-3.5 w-3.5" />}
                {aiBusy ? t("editor.aiRunning") : t("editor.aiAssist")}
              </Button>
            </DropdownMenu.Trigger>
            <DropdownMenu.Portal>
              <DropdownMenu.Content
                sideOffset={6}
                align="end"
                className="z-50 w-44 rounded-xl border border-hairline bg-card p-1 shadow-xl"
              >
                {AI_ACTIONS.map((action) => (
                  <DropdownMenu.Item
                    key={action.id}
                    disabled={aiBusy !== null}
                    onSelect={() => void runAi(action.id)}
                    className="flex cursor-pointer items-center gap-2 rounded-lg px-2.5 py-1.5 text-[12px] text-fg outline-none data-[highlighted]:bg-muted"
                  >
                    <Sparkles className="h-3.5 w-3.5 text-fg-muted" />
                    {t(action.key)}
                  </DropdownMenu.Item>
                ))}
                <DropdownMenu.Separator className="my-1 h-px bg-hairline" />
                <DropdownMenu.Item
                  onSelect={() => setCustomOpen(true)}
                  className="cursor-pointer rounded-lg px-2.5 py-1.5 text-[12px] text-fg outline-none data-[highlighted]:bg-muted"
                >
                  {t("editor.aiCustom")}
                </DropdownMenu.Item>
              </DropdownMenu.Content>
            </DropdownMenu.Portal>
          </DropdownMenu.Root>
        </div>
      </div>

      <div className="max-h-[62vh] overflow-y-auto px-4 py-1 sm:px-6">
        <EditorContent editor={editor} />
      </div>

      <div className="border-t border-hairline px-3 py-2 text-[10.5px] text-fg-muted">
        {t("editor.hint")}
      </div>

      <Dialog open={customOpen} onOpenChange={setCustomOpen}>
        <DialogContent className="max-w-md">
          <DialogHeader>
            <DialogTitle>{t("editor.aiCustom")}</DialogTitle>
          </DialogHeader>
          <Textarea
            value={customPrompt}
            onChange={(event) => setCustomPrompt(event.target.value)}
            placeholder={t("editor.aiPlaceholder")}
            rows={4}
          />
          <div className="mt-3 flex justify-end gap-2">
            <Button type="button" variant="ghost" size="sm" onClick={() => setCustomOpen(false)}>
              {t("shell.cancel")}
            </Button>
            <Button
              type="button"
              variant="primary"
              size="sm"
              disabled={!customPrompt.trim() || customBusy}
              onClick={() => {
                setCustomBusy(true);
                void runAi("custom", customPrompt.trim()).then(() => {
                  setCustomOpen(false);
                  setCustomPrompt("");
                });
              }}
            >
              {customBusy && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
              {t("editor.aiAssist")}
            </Button>
          </div>
        </DialogContent>
      </Dialog>
    </div>
  );
}
