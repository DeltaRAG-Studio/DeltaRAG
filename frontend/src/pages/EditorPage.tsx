import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ChevronRight, FileText, FolderGit2, Loader2, Search } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { toast } from "sonner";
import { api } from "@/api/client";
import { EffectiveDate, PublicationConfirmation, useFormalPublication } from "@/components/kb/FormalPublication";
import { DocumentEditor } from "@/components/editor/DocumentEditor";
import { Badge, Card, ConfirmDialog, Input } from "@/components/ui/primitives";
import { useI18n } from "@/i18n";
import { cn } from "@/lib/utils";
import { useAuthStore } from "@/stores/authStore";
import { useWorkspaceStore } from "@/stores/workspaceStore";
import { EditorHeader } from "@/components/editor/EditorHeader";
import { readEditorDraft, removeEditorDraft, writeEditorDraft, type EditorDraft } from "@/lib/editorDraft";

export function EditorPage() {
  const [searchParams] = useSearchParams();
  const tenantId = useAuthStore((state) => state.activeTenant?.tenant_id);
  const userId = useAuthStore((state) => state.currentUser?.user_id);
  const activeCollection = useWorkspaceStore((state) => state.activeCollection);
  const collection = searchParams.get("collection") || activeCollection;
  const externalId = searchParams.get("doc") || "";
  const identity = JSON.stringify([tenantId, userId, collection, externalId]);
  if (!externalId) return <EditorDocumentPicker collection={collection} identity={identity} />;
  return <DocumentSession key={identity} identity={identity} collection={collection} externalId={externalId} />;
}

function EditorDocumentPicker({ collection, identity }: { collection: string; identity: string }) {
  const { t, locale } = useI18n();
  const [query, setQuery] = useState("");
  const documents = useQuery({
    queryKey: ["editor-documents", collection, identity],
    queryFn: () => api.listDocuments(collection, false),
    enabled: Boolean(collection),
  });
  const editable = (documents.data ?? []).filter((doc) =>
    ["md", "markdown", "txt", "text", "plain"].includes(doc.source_format),
  );
  const q = query.trim().toLowerCase();
  const filtered = q
    ? editable.filter((doc) => `${doc.title || ""} ${doc.external_id}`.toLowerCase().includes(q))
    : editable;

  return (
    <div className="mx-auto w-full max-w-4xl space-y-5 px-4 py-6 sm:px-6">
      <div className="flex flex-wrap items-start justify-between gap-3 border-b border-hairline pb-4">
        <div className="space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="text-lg font-semibold tracking-tight text-fg sm:text-xl">
              {t("editor.selectDocument")}
            </h1>
            {collection && (
              <Badge className="font-mono text-[10.5px]">
                <FolderGit2 className="h-3 w-3 text-fg-muted" />
                {collection}
              </Badge>
            )}
          </div>
          <p className="text-xs text-fg-muted">
            {locale === "zh"
              ? "选择一篇 Markdown 或纯文本文档进入在线编辑与增量提交。"
              : "Pick a Markdown or plain-text document to edit and commit incrementally."}
          </p>
        </div>
        {editable.length > 4 && (
          <div className="relative w-full sm:w-60">
            <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-fg-muted" />
            <Input
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder={t("select.search")}
              className="pl-8"
            />
          </div>
        )}
      </div>

      {documents.isPending && (
        <div className="flex items-center justify-center gap-2 py-16 text-xs text-fg-muted">
          <Loader2 className="h-4 w-4 animate-spin" />
          <span>{t("common.loading")}</span>
        </div>
      )}

      {documents.error && (
        <Card className="rounded-xl border-delta-danger/30 bg-delta-danger/8 p-4 text-xs text-delta-danger">
          {documents.error.message}
        </Card>
      )}

      {documents.isSuccess && !editable.length && (
        <Card className="flex flex-col items-center justify-center gap-2 rounded-xl border-dashed p-10 text-center text-xs text-fg-muted">
          <FileText className="h-5 w-5 opacity-45" />
          <span>{t("docs.empty")}</span>
        </Card>
      )}

      {filtered.length > 0 && (
        <div className="grid gap-2.5 sm:grid-cols-2">
          {filtered.map((doc) => (
            <Link
              key={doc.lineage_id}
              to={`/editor?${new URLSearchParams({ collection, doc: doc.external_id })}`}
              className="group flex items-center justify-between gap-3 rounded-xl border border-hairline bg-card p-3.5 transition-colors hover:border-hairline-strong hover:bg-sidebar/40"
            >
              <div className="flex min-w-0 items-start gap-2.5">
                <span className="mt-0.5 inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-hairline bg-sidebar text-fg-secondary">
                  <FileText className="h-4 w-4" />
                </span>
                <div className="min-w-0">
                  <div className="truncate text-xs font-semibold text-fg">
                    {doc.title || doc.external_id}
                  </div>
                  <div className="mt-0.5 flex items-center gap-1.5 font-mono text-[10.5px] text-fg-muted">
                    <span className="uppercase">{doc.source_format}</span>
                    <span>·</span>
                    <span>v{doc.current_version}</span>
                  </div>
                </div>
              </div>
              <ChevronRight className="h-4 w-4 shrink-0 text-fg-muted transition-transform group-hover:translate-x-0.5 group-hover:text-fg" />
            </Link>
          ))}
        </div>
      )}
    </div>
  );
}

function DocumentSession({ identity, collection, externalId }: {
  identity: string; collection: string; externalId: string;
}) {
  const { t } = useI18n();
  const navigate = useNavigate();
  const qc = useQueryClient();

  const publication = useFormalPublication(collection);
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
        publication_status: publication.publicationStatus,
        valid_from: publication.formalOnly ? publication.validFrom.trim() : undefined,
        source_format: contentQuery.data?.source_format || "md",
      }),
    onSuccess: (receipt, submitted) => {
      publication.setConfirmed(false);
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
    <div className="mx-auto flex h-full w-full max-w-[104rem] flex-col p-4 sm:p-6">
      <EditorHeader
        title={title}
        collection={collection}
        externalId={externalId}
        version={version}
        characters={characters}
        dirty={dirty}
        editable={editable}
        submitting={submitMutation.isPending}
        needsConfirmation={publication.needsConfirmation}
        onBack={goBack}
        onSaveDraft={() => saveDraft(false)}
        onSubmit={() => submitMutation.mutate(markdown)}
      />

      {editable && publication.formalOnly && (
        <div className="mb-3 grid items-end gap-3 sm:grid-cols-2">
          <EffectiveDate publication={publication} disabled={submitMutation.isPending} />
          <PublicationConfirmation publication={publication} disabled={submitMutation.isPending} />
        </div>
      )}

      {contentQuery.isLoading ? (
        <div className="flex flex-1 items-center justify-center gap-2 py-24 text-xs text-fg-muted">
          <Loader2 className="h-4 w-4 animate-spin" />
          {t("editor.title")}
        </div>
      ) : contentQuery.isError ? (
        <Card className="p-6 text-sm text-fg-secondary">
          {(contentQuery.error as Error).message}
        </Card>
      ) : contentQuery.data && !editable ? (
        <Card className="flex min-h-0 flex-1 flex-col space-y-3 p-6">
          <div className="flex shrink-0 items-center gap-2 text-sm font-medium">
            <FileText className="h-4 w-4 text-fg-muted" />
            {t("editor.readOnly")}
          </div>
          <p className="shrink-0 text-xs text-fg-muted">{contentQuery.data.reason}</p>
          <pre className="min-h-0 flex-1 overflow-auto whitespace-pre-wrap rounded-xl border border-hairline bg-sidebar/40 p-4 font-mono text-[11.5px] leading-relaxed text-fg-secondary">
            {contentQuery.data.content}
          </pre>
        </Card>
      ) : (
        <div className={cn("flex min-h-0 flex-1 flex-col", !editable && "pointer-events-none opacity-70")}>
          <DocumentEditor
            key={editorKey}
            collection={collection}
            initialContent={editorSeed}
            editable={editable}
            draft={draft}
            version={version}
            onRestoreDraft={() => {
              if (!draft) return;
              publication.setConfirmed(false);
              setEditorSeed(draft.markdown);
              setMarkdown(draft.markdown);
              setCharacters(draft.markdown.length);
              setEditorKey((key) => key + 1);
              setDraft(null);
            }}
            onDiscardDraft={() => {
              removeEditorDraft(draftKey);
              setDraft(null);
            }}
            onChange={(next, chars) => {
              if (next !== markdownRef.current) publication.setConfirmed(false);
              setMarkdown(next);
              setCharacters(chars);
            }}
          />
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
