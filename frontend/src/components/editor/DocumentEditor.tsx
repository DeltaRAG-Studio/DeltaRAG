import { EditorFormatting, ToolButton } from "@/components/editor/EditorFormatting";
import { useQuery } from "@tanstack/react-query";
import { useAuthStore } from "@/stores/authStore";
import { EditorOutline } from "@/components/editor/EditorOutline";
import { EditorWritingSidebar } from "@/components/editor/EditorWritingSidebar";
import Placeholder from "@tiptap/extension-placeholder";
import { EditorContent, Node, useEditor, type Editor } from "@tiptap/react";
import StarterKit from "@tiptap/starter-kit";
import { History, ImagePlus, ListTree, Loader2, Wand2, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { toast } from "sonner";
import { api } from "@/api/client";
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
import type { EditorDraft } from "@/lib/editorDraft";
import { markdownToHtml, tiptapToMarkdown } from "@/lib/editorMarkdown";
import { cn } from "@/lib/utils";

interface DocumentEditorProps {
  collection: string;
  initialContent: string;
  editable: boolean;
  draft?: EditorDraft | null;
  version?: number;
  onRestoreDraft?: () => void;
  onDiscardDraft?: () => void;
  onChange?: (markdown: string, characters: number) => void;
  onReady?: (editor: Editor) => void;
}

const EditorImage = Node.create({
  name: "image",
  group: "block",
  atom: true,
  draggable: true,
  addAttributes: () => ({ src: { default: "" }, alt: { default: "" } }),
  parseHTML: () => [{ tag: 'img[src^="/blobs/"]' }],
  renderHTML: ({ HTMLAttributes }) => ["img", {
    ...HTMLAttributes, class: "my-4 max-w-full rounded-lg", loading: "lazy",
  }],
});

export function DocumentEditor({
  collection,
  initialContent,
  editable,
  draft,
  version,
  onRestoreDraft,
  onDiscardDraft,
  onChange,
  onReady,
}: DocumentEditorProps) {
  const { t, locale } = useI18n();
  const zh = locale === "zh";
  const [outlineOpen, setOutlineOpen] = useState(true);
  const [writingOpen, setWritingOpen] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [pendingImage, setPendingImage] = useState<{ file: File; previewUrl: string } | null>(null);
  const [imageCaption, setImageCaption] = useState("");
  const imageInput = useRef<HTMLInputElement>(null);
  const writingPanel = useRef<HTMLDivElement>(null);
  const { activeTenant, currentUser } = useAuthStore();
  const { data: features } = useQuery({
    queryKey: ["chat-meta", activeTenant?.tenant_id ?? "default", currentUser?.user_id],
    queryFn: api.getChatMeta,
    enabled: editable,
  });
  const writingEnabled = features?.model_purposes?.writing !== false;

  const showWriting = writingOpen && writingEnabled;
  useEffect(() => {
    if (showWriting && window.matchMedia("(width < 1280px)").matches) {
      writingPanel.current?.scrollIntoView({ block: "nearest" });
    }
  }, [showWriting]);

  useEffect(() => {
    return () => {
      if (pendingImage) URL.revokeObjectURL(pendingImage.previewUrl);
    };
  }, [pendingImage]);

  const editor = useEditor({
    immediatelyRender: false,
    editable,
    extensions: [
      StarterKit.configure({
        heading: { levels: [1, 2, 3, 4, 5, 6] },
        link: { openOnClick: false, autolink: true },
      }),
      EditorImage,
      Placeholder.configure({ placeholder: t("editor.placeholder") }),
    ],
    content: markdownToHtml(initialContent),
    editorProps: {
      attributes: {
        class:
          "prose-deltarag min-h-full max-w-none px-1 py-3 text-[14px] leading-relaxed text-fg focus:outline-none",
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

  const closeImageDialog = () => {
    if (uploading) return;
    setPendingImage(null);
    setImageCaption("");
  };

  const confirmUploadImage = async () => {
    if (!editor || !pendingImage) return;
    setUploading(true);
    try {
      const image = await api.uploadEditorImage(collection, pendingImage.file);
      if (!editor.isDestroyed) {
        editor.chain().focus().insertContent({ type: "image", attrs: { src: image.url, alt: imageCaption.trim() } }).run();
        if (!image.visual_index) toast.info(t("editor.textImageNotice"));
      }
      setPendingImage(null);
      setImageCaption("");
    } catch (error) {
      toast.error(error instanceof Error ? error.message : String(error));
    } finally {
      setUploading(false);
    }
  };

  const draftTimeLabel = draft
    ? new Date(draft.savedAt).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })
    : "";
  const draftFullTitle = draft
    ? `${t("editor.draftAvailable")} · ${new Date(draft.savedAt).toLocaleString()}${
        version !== undefined && draft.version !== version ? ` · ${t("editor.draftStale")} v${draft.version}` : ""
      }`
    : "";

  const gridClass =
    outlineOpen && showWriting
      ? "lg:grid-cols-[minmax(10.5rem,13rem)_minmax(0,1fr)] xl:grid-cols-[minmax(10.5rem,13rem)_minmax(0,1fr)_minmax(20rem,24rem)]"
      : outlineOpen
        ? "lg:grid-cols-[minmax(10.5rem,13rem)_minmax(0,1fr)]"
        : showWriting
          ? "xl:grid-cols-[minmax(0,1fr)_minmax(20rem,24rem)]"
          : "grid-cols-1";

  return (
    <div
      className={cn(
        "grid min-h-0 flex-1 min-w-0 items-stretch gap-3.5 xl:grid-rows-[minmax(0,1fr)]",
        !showWriting && "lg:grid-rows-[minmax(0,1fr)]",
        !outlineOpen && !showWriting && "grid-rows-[minmax(0,1fr)]",
        gridClass,
      )}
    >
      {editor && outlineOpen && (
        <EditorOutline editor={editor} onCollapse={() => setOutlineOpen(false)} />
      )}

      <div className="flex h-full min-h-[22rem] min-w-0 flex-col overflow-hidden rounded-xl border border-hairline bg-card">
        {/* Compact Unified Editor Toolbar */}
        <div className="flex shrink-0 flex-wrap items-center gap-1 border-b border-hairline bg-sidebar/40 px-2.5 py-1.5">
          <ToolButton
            label={outlineOpen ? (zh ? "收起目录" : "Hide outline") : (zh ? "展开目录" : "Show outline")}
            active={outlineOpen}
            onClick={() => setOutlineOpen((open) => !open)}
          >
            <ListTree className="h-3.5 w-3.5" />
          </ToolButton>

          <span className="mx-1 h-4 w-px bg-hairline" />

          <EditorFormatting editor={editor} editable={editable} />
          <input
            type="file"
            hidden
            ref={imageInput}
            accept="image/png,image/jpeg,image/webp"
            onChange={(event) => {
              const file = event.target.files?.[0];
              event.target.value = "";
              if (!file) return;
              const previewUrl = URL.createObjectURL(file);
              setImageCaption(file.name.replace(/\.[^.]+$/, ""));
              setPendingImage({ file, previewUrl });
            }}
          />
          <ToolButton label={t("editor.insertImage")} disabled={!editable || uploading} onClick={() => imageInput.current?.click()}>
            {uploading ? <Loader2 className="size-3.5 animate-spin" /> : <ImagePlus className="size-3.5" />}
          </ToolButton>

          {/* Right Toolbar Actions: Inline Compact Draft Pill + AI Writing Toggle */}
          <div className="ms-auto flex flex-wrap items-center gap-1.5">
            {draft && onRestoreDraft && onDiscardDraft && (
              <div
                title={draftFullTitle}
                className="inline-flex h-7 items-center gap-1.5 rounded-full border border-delta-shifted/30 bg-delta-shifted/10 pl-2.5 pr-1 text-[11px] text-fg-secondary"
              >
                <History className="h-3 w-3 shrink-0 text-delta-shifted" />
                <span className="hidden sm:inline">{zh ? "草稿" : "Draft"}</span>
                <span className="font-mono text-[10.5px] text-fg-muted tabular-nums">{draftTimeLabel}</span>
                <button
                  type="button"
                  onClick={onRestoreDraft}
                  className="cursor-pointer rounded-full bg-card px-2 py-0.5 text-[10.5px] font-medium text-fg shadow-2xs transition-colors hover:bg-muted"
                >
                  {t("editor.restoreDraft")}
                </button>
                <button
                  type="button"
                  aria-label={t("editor.discardDraft")}
                  title={t("editor.discardDraft")}
                  onClick={onDiscardDraft}
                  className="inline-flex h-5 w-5 cursor-pointer items-center justify-center rounded-full text-fg-muted transition-colors hover:bg-muted hover:text-fg"
                >
                  <X className="h-3 w-3" />
                </button>
              </div>
            )}

            <Button
              type="button"
              variant={showWriting ? "primary" : "secondary"}
              size="sm"
              className="h-7"
              aria-expanded={writingOpen}
              disabled={!editor || !editable || !writingEnabled}
              onClick={() => setWritingOpen(!writingOpen)}
            >
              <Wand2 className="size-3.5" />
              {t("editor.aiAssist")}
            </Button>
          </div>
        </div>

        <div className="flex-1 overflow-y-auto px-4 py-4 sm:px-7">
          <EditorContent editor={editor} />
        </div>
      </div>

      {editor && showWriting && (
        <div ref={writingPanel} className={cn("min-w-0 xl:h-full xl:min-h-0", outlineOpen && "lg:col-span-2 xl:col-span-1")}>
          <EditorWritingSidebar editor={editor} onClose={() => setWritingOpen(false)} />
        </div>
      )}

      <Dialog open={pendingImage !== null} onOpenChange={(open) => { if (!open) closeImageDialog(); }}>
        <DialogContent className="max-w-md rounded-2xl">
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2">
              <ImagePlus className="h-4 w-4 text-fg-muted" />
              {t("editor.insertImage")}
            </DialogTitle>
            <DialogDescription>
              {t("editor.imageCaption")}
            </DialogDescription>
          </DialogHeader>
          {pendingImage && (
            <form
              className="space-y-4"
              onSubmit={(event) => {
                event.preventDefault();
                void confirmUploadImage();
              }}
            >
              <div className="flex max-h-48 items-center justify-center overflow-hidden rounded-xl border border-hairline bg-sidebar/40 p-2">
                <img
                  src={pendingImage.previewUrl}
                  alt={imageCaption || pendingImage.file.name}
                  className="max-h-44 rounded-lg object-contain"
                />
              </div>
              <label className="block space-y-1.5">
                <span className="text-[11px] font-medium text-fg-secondary">
                  {t("editor.imageCaption")}
                </span>
                <Input
                  autoFocus
                  value={imageCaption}
                  onChange={(event) => setImageCaption(event.target.value)}
                  placeholder={pendingImage.file.name}
                />
              </label>
              <div className="flex justify-end gap-2">
                <Button type="button" variant="ghost" size="sm" disabled={uploading} onClick={closeImageDialog}>
                  {t("shell.cancel")}
                </Button>
                <Button type="submit" variant="primary" size="sm" disabled={uploading}>
                  {uploading && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                  {uploading ? (zh ? "正在上传…" : "Uploading…") : (zh ? "上传并插入" : "Upload & insert")}
                </Button>
              </div>
            </form>
          )}
        </DialogContent>
      </Dialog>
    </div>
  );
}
