import { conversationPath } from "@/lib/chatRoutes";
import { useMutation, useQuery } from "@tanstack/react-query";
import { ArrowLeft, Copy, Globe2, Loader2, Lock, Share2, Users } from "lucide-react";
import { useEffect } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { toast } from "sonner";
import { ApiError, api } from "@/api/client";
import { MarkdownRenderer } from "@/components/chat/MarkdownRenderer";
import { OfflineBanner } from "@/components/layout/PwaManager";
import { BrandLogo } from "@/components/ui/BrandLogo";
import { Badge, Button } from "@/components/ui/primitives";
import { useI18n } from "@/i18n";
import { cn, formatDateTime } from "@/lib/utils";
import { useAuthStore } from "@/stores/authStore";

const SCOPE_ICON = { workspace: Lock, tenants: Users, public: Globe2 } as const;

export function SharedConversationPage() {
  const { token = "" } = useParams();
  const navigate = useNavigate();
  const { t, locale } = useI18n();
  const currentUser = useAuthStore((state) => state.currentUser);
  const loaded = useAuthStore((state) => state.loaded);
  const refreshAuth = useAuthStore((state) => state.refresh);

  useEffect(() => {
    if (!loaded) void refreshAuth();
  }, [loaded, refreshAuth]);

  const shareQuery = useQuery({
    queryKey: ["public-share", token, currentUser?.user_id],
    queryFn: () => api.getPublicShare(token),
    enabled: Boolean(token) && loaded,
    retry: false,
  });

  const cloneMutation = useMutation({
    mutationFn: () => api.clonePublicShare(token),
    onSuccess: ({ conversation }) => {
      toast.success(t("share.cloneSuccess"));
      navigate(conversationPath(conversation.conversation_id));
    },
    onError: (err: Error) => toast.error(err.message),
  });

  const share = shareQuery.isFetchedAfterMount ? shareQuery.data : undefined;
  const error = shareQuery.error;

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(window.location.href);
      toast.success(t("share.copied"));
    } catch {
      toast.error(window.location.href);
    }
  };

  const ScopeIcon = share ? SCOPE_ICON[share.scope] : Lock;

  return (
    <div className="flex min-h-dvh flex-col bg-canvas text-fg">
      <OfflineBanner />
      <header className="sticky top-0 z-10 border-b border-hairline bg-canvas/85 backdrop-blur-md">
        <div className="mx-auto flex max-w-4xl flex-wrap items-center justify-between gap-3 px-4 py-3 sm:px-6">
          <div className="flex min-w-0 items-center gap-3">
            <Link to={currentUser ? "/overview" : "/login"} className="inline-flex items-center gap-2">
              <BrandLogo className="h-6 w-6" />
              <span className="text-sm font-semibold tracking-tight">DeltaRAG</span>
            </Link>
            <span className="hidden h-4 w-px bg-hairline sm:block" />
            <span className="hidden items-center gap-1.5 text-xs text-fg-muted sm:flex">
              <Share2 className="h-3.5 w-3.5" />
              {t("share.viewTitle")}
            </span>
          </div>
          <div className="flex items-center gap-2">
            <Button type="button" variant="ghost" size="sm" onClick={() => void copy()}>
              <Copy className="h-3.5 w-3.5" />
              {t("share.copy")}
            </Button>
            {!loaded ? null : currentUser ? (
              share?.can_clone ? (
                <Button
                  type="button"
                  variant="primary"
                  size="sm"
                  disabled={cloneMutation.isPending}
                  onClick={() => cloneMutation.mutate()}
                >
                  {cloneMutation.isPending && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                  {t("share.clone")}
                </Button>
              ) : null
            ) : (
              <Link
                to={`/login?next=${encodeURIComponent(`/share/${token}`)}`}
                className="inline-flex h-8 items-center rounded-lg border border-hairline bg-card px-2.5 text-xs font-medium text-fg hover:bg-muted"
              >
                {t("share.signIn")}
              </Link>
            )}
            <Link
              to={currentUser ? "/overview" : "/login"}
              className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-hairline bg-card px-2.5 text-xs text-fg-secondary hover:text-fg"
            >
              <ArrowLeft className="h-3.5 w-3.5" />
              {t("share.back")}
            </Link>
          </div>
        </div>
      </header>

      <main className="mx-auto w-full max-w-4xl flex-1 px-4 py-6 sm:px-6">
        {shareQuery.isLoading ? (
          <div className="flex flex-col items-center justify-center gap-3 py-32 text-fg-muted">
            <Loader2 className="h-5 w-5 animate-spin" />
            <span className="text-xs">{locale === "zh" ? "正在加载…" : "Loading…"}</span>
          </div>
        ) : share ? (
          <div className="space-y-5">
            <section className="rounded-2xl border border-hairline bg-card p-4 sm:p-5">
              <div className="flex flex-wrap items-center gap-2">
                <Badge className="gap-1.5">
                  <ScopeIcon className="h-3 w-3" />
                  {share.scope === "workspace"
                    ? t("share.scopeWorkspace")
                    : share.scope === "tenants"
                      ? t("share.scopeTenants")
                      : t("share.scopePublic")}
                </Badge>
                <Badge>{t("share.viewOnly")}</Badge>
                <span className="text-[11px] text-fg-muted">
                  {t("share.messages", { count: share.conversation.message_count })}
                </span>
                {share.conversation.created_at && (
                  <span className="text-[11px] text-fg-muted">
                    {formatDateTime(share.conversation.created_at)}
                  </span>
                )}
              </div>
              <h1 className="mt-3 truncate text-lg font-semibold tracking-tight">
                {share.conversation.title || t("share.viewTitle")}
              </h1>
              <p className="mt-1 text-xs text-fg-muted">
                {share.conversation.model || "model"} · {share.conversation.collection_name}
              </p>
              {!share.can_clone && share.scope !== "public" && !currentUser && (
                <p className="mt-3 rounded-lg border border-hairline bg-sidebar/50 px-3 py-2 text-[11.5px] text-fg-muted">
                  {t("share.loginToClone")}
                </p>
              )}
            </section>

            <div className="space-y-4">
              {share.messages.map((message) => (
                <article
                  key={message.message_id}
                  className={cn(
                    "rounded-2xl border p-4",
                    message.role === "user"
                      ? "border-hairline bg-sidebar/50"
                      : "border-hairline bg-card",
                  )}
                >
                  <div className="mb-2 flex items-center gap-2 text-[11px] text-fg-muted">
                    <span className="font-medium text-fg-secondary">
                      {message.role === "user" ? (locale === "zh" ? "提问" : "Question") : "DeltaRAG"}
                    </span>
                    {message.model && <span className="font-mono">{message.model}</span>}
                  </div>
                  {message.content ? (
                    <MarkdownRenderer publicShare content={message.content} className="text-[13.5px] leading-relaxed" />
                  ) : (
                    <p className="text-xs text-fg-muted">—</p>
                  )}
                </article>
              ))}
            </div>

            <p className="text-center text-[11px] text-fg-muted">{t("share.subtitle")}</p>
          </div>
        ) : (
          <div className="mx-auto max-w-md rounded-2xl border border-hairline bg-card p-6 text-center">
            <div className="mx-auto flex size-10 items-center justify-center rounded-full bg-muted">
              <Lock className="h-4 w-4 text-fg-muted" />
            </div>
            <h1 className="mt-3 text-base font-semibold">
              {error instanceof ApiError && error.status === 403
                ? t("share.restricted")
                : t("share.notFound")}
            </h1>
            <p className="mt-1.5 text-xs leading-relaxed text-fg-muted">
              {error instanceof Error ? error.message : t("share.notFound")}
            </p>
            {error instanceof ApiError && error.status === 403 && !currentUser && (
              <Link
                to={`/login?next=${encodeURIComponent(`/share/${token}`)}`}
                className="mt-4 inline-flex h-9 items-center rounded-lg bg-fg px-3 text-xs font-medium text-canvas"
              >
                {t("share.signIn")}
              </Link>
            )}
            <div className="mt-4">
              <Button
                type="button"
                variant="secondary"
                size="sm"
                onClick={() => {
                  void refreshAuth();
                  void shareQuery.refetch();
                }}
              >
                {t("auth.checkStatus")}
              </Button>
            </div>
          </div>
        )}
      </main>
    </div>
  );
}
