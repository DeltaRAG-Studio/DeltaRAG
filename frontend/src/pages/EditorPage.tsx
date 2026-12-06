import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { FileText, Loader2 } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { toast } from "sonner";
import { api } from "@/api/client";
import { DocumentEditor } from "@/components/editor/DocumentEditor";
import { Card, ConfirmDialog } from "@/components/ui/primitives";
import { useI18n } from "@/i18n";
import { cn } from "@/lib/utils";
import { useAuthStore } from "@/stores/authStore";
import { EditorHeader } from "@/components/editor/EditorHeader";
import { EditorDraftBanner } from "@/components/editor/EditorDraftBanner";
import { readEditorDraft, removeEditorDraft, writeEditorDraft, type EditorDraft } from "@/lib/editorDraft";

export function EditorPage() {
  const [searchParams] = useSearchParams();
  const tenantId = useAuthStore((state) => state.activeTenant?.tenant_id);
  const userId = useAuthStore((state) => state.currentUser?.user_id);
  const collection = searchParams.get("collection") || "";
  const externalId = searchParams.get("doc") || "";
  const identity = JSON.stringify([tenantId, userId, collection, externalId]);
  return <DocumentSession key={identity} identity={identity} collection={collection} externalId={externalId} />;
}

function DocumentSession({ identity, collection, externalId }: {
  identity: string; collection: string; externalId: string;
}) {
  const { t } = useI18n();
  const navigate = useNavigate();
  const qc = useQueryClient();

  const contentQuery = useQuery({
    queryKey: ["document-content", collection, externalId, identity],
    queryFn: () => api.getDocumentContent(collection, externalId),
    enabled: Boolean(collection && externalId),
    retry: false,
  });

  const draftKey = `deltarag-editor-draft-v2:${identity}`;
  const [markdown, setMarkdown] = useState("");
  const [characters, setCharacters] = useState(0);
  const [baseline, setBaseline] = useState("");
  const [version, setVersion] = useState(0);
  const [editorSeed, setEditorSeed] = useState("");
  const [editorKey, setEditorKey] = useState(0);
  const [draft, setDraft] = useState<EditorDraft | null>(null);
  const [leaveOpen, setLeaveOpen] = useState(false);
  const initialized = useRef(false);
  const markdownRef = useRef(markdown);
  markdownRef.current = markdown;

  useEffect(() => {
    const data = contentQuery.data;
    if (!data || initialized.current) return;
    initialized.current = true;
    setMarkdown(data.content);
    setBaseline(data.content);
    setVersion(data.version);
    setCharacters(data.content.length);
    setEditorSeed(data.content);
    setEditorKey((key) => key + 1);
    const saved = readEditorDraft(draftKey);
    if (saved?.markdown !== data.content) setDraft(saved);
  }, [contentQuery.data, draftKey]);

  const dirty = markdown !== baseline;

  const saveDraft = useCallback((silent = false) => {
    const payload: EditorDraft = { markdown: markdownRef.current, savedAt: Date.now(), version };
    try {
      writeEditorDraft(draftKey, payload);
      setDraft(payload);
      if (!silent) toast.success(t("editor.draftSaved"));
    } catch {
      if (!silent) toast.error(t("editor.draftFailed"));
    }
  }, [draftKey, t, version]);

  useEffect(() => {
    if (!dirty) return;
    const timer = window.setInterval(() => saveDraft(true), 20000);
    return () => window.clearInterval(timer);
  }, [dirty, saveDraft]);

  useEffect(() => {
    const handler = (event: BeforeUnloadEvent) => {
      if (!dirty) return;
      event.preventDefault();
      event.returnValue = "";
    };
    window.addEventListener("beforeunload", handler);
    return () => window.removeEventListener("beforeunload", handler);
  }, [dirty]);

  const submitMutation = useMutation({
    mutationFn: (submitted: string) =>
      api.upsertText(collection, {
        external_id: externalId,
        title: contentQuery.data?.title,
        content: submitted,
        source_format: contentQuery.data?.source_format || "md",
      }),
    onSuccess: (receipt, submitted) => {
      setVersion(receipt.version);
      setBaseline(submitted);
      if (markdownRef.current === submitted) {
        removeEditorDraft(draftKey);
        setDraft(null);
      }
      toast.success(t("editor.submitted", { version: receipt.version }));
      qc.invalidateQueries({ queryKey: ["documents", collection] });
      qc.invalidateQueries({ queryKey: ["document-content", collection, externalId] });
    },
    onError: (err: Error) => toast.error(err.message),
  });

  const title = contentQuery.data?.title || externalId;
  const editable = contentQuery.data?.editable ?? false;
  const goBack = () => {
    if (dirty) {
      setLeaveOpen(true);
      return;
    }
    navigate("/documents");
  };

  return (
    <div className="mx-auto w-full max-w-4xl px-4 py-5 sm:px-6">
      <EditorHeader
        title={title}
        collection={collection}
        externalId={externalId}
        version={version}
        characters={characters}
        dirty={dirty}
        editable={editable}
        submitting={submitMutation.isPending}
        onBack={goBack}
        onSaveDraft={() => saveDraft(false)}
        onSubmit={() => submitMutation.mutate(markdown)}
      />

      {contentQuery.isLoading ? (
        <div className="flex items-center justify-center gap-2 py-24 text-xs text-fg-muted">
          <Loader2 className="h-4 w-4 animate-spin" />
          {t("editor.title")}
        </div>
      ) : contentQuery.isError ? (
        <Card className="p-6 text-sm text-fg-secondary">
          {(contentQuery.error as Error).message}
        </Card>
      ) : contentQuery.data && !editable ? (
        <Card className="space-y-3 p-6">
          <div className="flex items-center gap-2 text-sm font-medium">
            <FileText className="h-4 w-4 text-fg-muted" />
            {t("editor.readOnly")}
          </div>
          <p className="text-xs text-fg-muted">{contentQuery.data.reason}</p>
          <pre className="max-h-[50vh] overflow-auto whitespace-pre-wrap rounded-xl border border-hairline bg-sidebar/40 p-4 font-mono text-[11.5px] leading-relaxed text-fg-secondary">
            {contentQuery.data.content}
          </pre>
        </Card>
      ) : (
        <div className="space-y-3">
          {draft && (
            <EditorDraftBanner
              draft={draft}
              version={version}
              onRestore={() => {
                setEditorSeed(draft.markdown);
                setMarkdown(draft.markdown);
                setCharacters(draft.markdown.length);
                setEditorKey((key) => key + 1);
                setDraft(null);
              }}
              onDiscard={() => {
                removeEditorDraft(draftKey);
                setDraft(null);
              }}
            />
          )}

          <div className={cn(!editable && "pointer-events-none opacity-70")}>
            <DocumentEditor
              key={editorKey}
              initialContent={editorSeed}
              editable={editable}
              onChange={(next, chars) => {
                setMarkdown(next);
                setCharacters(chars);
              }}
            />
          </div>


        </div>
      )}

      <ConfirmDialog
        open={leaveOpen}
        onOpenChange={setLeaveOpen}
        title={t("editor.unsaved")}
        description={t("editor.leaveConfirm")}
        confirmLabel={t("editor.back")}
        cancelLabel={t("shell.cancel")}
        variant="primary"
        onConfirm={() => {
          setLeaveOpen(false);
          navigate("/documents");
        }}
      />
    </div>
  );
}
