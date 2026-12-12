import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { Clock, LogOut, RefreshCw } from "lucide-react";
import { lazy, Suspense, useEffect, type ReactNode } from "react";
import { BrowserRouter, Navigate, Route, Routes, useLocation, useNavigate } from "react-router-dom";
import { Toaster } from "sonner";
import { registerUnauthorizedHandler } from "@/api/client";
import { PwaManager } from "@/components/layout/PwaManager";
import { ErrorBoundary } from "@/components/ui/ErrorBoundary";
import { Button } from "@/components/ui/primitives";
import { RouteFallback } from "@/components/layout/RouteFallback";
import { AuthBootSkeleton } from "@/components/ui/Skeleton";
import { OAuthTermsGate } from "@/components/access/OAuthTermsGate";
import { applyLocaleToDom, useI18n } from "@/i18n";
import { PageTitleManager } from "@/components/layout/PageTitleManager";
import { ErrorPage } from "@/pages/ErrorPage";
import { AccessAppeal } from "@/components/access/AccessAppeal";
import { useAuthStore } from "@/stores/authStore";
import { registerGlobalNavigate } from "@/stores/chatStreamStore";
import { applyThemeToDom, useWorkspaceStore } from "@/stores/workspaceStore";

// Route-level code splitting so LandingPage never eagerly downloads AppShell/Chat/Markdown/Table/Settings bundles
const AppShell = lazy(() =>
  import("@/components/layout/AppShell").then((m) => ({ default: m.AppShell })),
);
const LandingPage = lazy(() =>
  import("@/pages/LandingPage").then((m) => ({ default: m.LandingPage })),
);
const LegalPage = lazy(() =>
  import("@/pages/LegalPage").then((m) => ({ default: m.LegalPage })),
);
const SharedConversationPage = lazy(() =>
  import("@/pages/SharedConversationPage").then((m) => ({ default: m.SharedConversationPage })),
);
const EditorPage = lazy(() =>
  import("@/pages/EditorPage").then((m) => ({ default: m.EditorPage })),
);
const OverviewPage = lazy(() =>
  import("@/pages/OverviewPage").then((m) => ({ default: m.OverviewPage })),
);
const ChatPage = lazy(() =>
  import("@/pages/ChatPage").then((m) => ({ default: m.ChatPage })),
);
const DocumentsPage = lazy(() =>
  import("@/pages/DocumentsPage").then((m) => ({ default: m.DocumentsPage })),
);
const KnowledgeBasesPage = lazy(() =>
  import("@/pages/KnowledgeBasesPage").then((m) => ({ default: m.KnowledgeBasesPage })),
);
const PeoplePage = lazy(() =>
  import("@/pages/PeoplePage").then((m) => ({ default: m.PeoplePage })),
);
const DiffWorkbenchPage = lazy(() =>
  import("@/pages/DiffWorkbenchPage").then((m) => ({ default: m.DiffWorkbenchPage })),
);
const SearchPlaygroundPage = lazy(() =>
  import("@/pages/SearchPlaygroundPage").then((m) => ({ default: m.SearchPlaygroundPage })),
);
const UsagePage = lazy(() =>
  import("@/pages/UsagePage").then((m) => ({ default: m.UsagePage })),
);
const BenchmarkPage = lazy(() =>
  import("@/pages/BenchmarkPage").then((m) => ({ default: m.BenchmarkPage })),
);
const TreeExplorerPage = lazy(() =>
  import("@/pages/TreeExplorerPage").then((m) => ({ default: m.TreeExplorerPage })),
);
const SettingsMcpPage = lazy(() =>
  import("@/pages/SettingsMcpPage").then((m) => ({ default: m.SettingsMcpPage })),
);

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 10_000,
      refetchOnWindowFocus: false,
      retry: 1,
    },
  },
});

function GlobalNavBridge() {
  const navigate = useNavigate();
  useEffect(() => {
    registerGlobalNavigate((to) => navigate(to));
  }, [navigate]);
  return null;
}

function RequireAuth({ children }: { children: ReactNode }) {
  const { t } = useI18n();
  const location = useLocation();
  const { loaded, currentUser, accessBlock, refresh, logout } = useAuthStore();

  useEffect(() => {
    if (!loaded) {
      void refresh();
    }
  }, [loaded, refresh]);

  if (!loaded) {
    return <AuthBootSkeleton />;
  }

  if (!currentUser) {
    const next = encodeURIComponent(`${location.pathname}${location.search}`);
    return <Navigate to={`/login?next=${next}`} replace />;
  }

  if (accessBlock && !(accessBlock.scope === "workspace" && currentUser.role === "admin" && location.pathname.startsWith("/settings/users"))) {
    return (
      <div className="flex min-h-dvh items-center justify-center bg-canvas px-4 py-12 text-fg">
        <AccessAppeal block={accessBlock} />
      </div>
    );
  }

  if (currentUser.required_terms_version) {
    return <OAuthTermsGate version={currentUser.required_terms_version} />;
  }

  if (currentUser.role === "pending") {
    return (
      <div className="flex min-h-dvh items-center justify-center bg-canvas px-4 text-fg pt-safe pb-safe">
        <div className="w-full max-w-md rounded-2xl border border-hairline-strong bg-card p-6 shadow-xl text-center space-y-4">
          <div className="mx-auto flex h-11 w-11 items-center justify-center rounded-full bg-delta-inserted/15 text-delta-inserted">
            <Clock className="h-5 w-5" />
          </div>
          <div className="space-y-1.5">
            <h1 className="text-base font-semibold text-fg">{t("auth.pendingTitle")}</h1>
            <p className="text-xs leading-relaxed text-fg-muted">
              {t("auth.pendingDesc", { email: currentUser.email })}
            </p>
          </div>
          <div className="flex flex-wrap items-center justify-center gap-2 pt-1">
            <Button variant="secondary" size="sm" onClick={() => void refresh()}>
              <RefreshCw className="h-3.5 w-3.5" />
              {t("auth.checkStatus")}
            </Button>
            <Button variant="ghost" size="sm" onClick={() => void logout()}>
              <LogOut className="h-3.5 w-3.5" />
              {t("auth.signOut")}
            </Button>
          </div>
        </div>
      </div>
    );
  }

  return <>{children}</>;
}

export function App() {
  const theme = useWorkspaceStore((s) => s.theme);
  const locale = useWorkspaceStore((s) => s.locale);

  useEffect(() => {
    applyLocaleToDom(locale);
  }, [locale]);

  useEffect(() => {
    applyThemeToDom(theme);
    if (theme !== "system") return;
    const mq = window.matchMedia("(prefers-color-scheme: dark)");
    const listener = () => applyThemeToDom("system");
    mq.addEventListener("change", listener);
    return () => mq.removeEventListener("change", listener);
  }, [theme]);

  useEffect(() => {
    let refreshing = false;
    registerUnauthorizedHandler(() => {
      if (refreshing) return;
      refreshing = true;
      void useAuthStore
        .getState()
        .refresh()
        .finally(() => {
          refreshing = false;
        });
    });
    return useAuthStore.subscribe((state, previous) => {
      if (state.currentUser?.user_id !== previous.currentUser?.user_id || state.demoMode !== previous.demoMode) {
        queryClient.clear();
      }
    });
  }, []);

  return (
    <QueryClientProvider client={queryClient}>
      <ErrorBoundary>
        <BrowserRouter>
          <GlobalNavBridge />
          <PageTitleManager />
          <Suspense fallback={<RouteFallback />}>
            <Routes>
              <Route path="/" element={<LandingPage />} />
              <Route path="/login" element={<LandingPage />} />
              <Route path="/legal/terms" element={<LegalPage kind="terms" />} />
              <Route path="/legal/privacy" element={<LegalPage kind="privacy" />} />
              <Route path="/share/:token" element={<SharedConversationPage />} />
              <Route
                element={
                  <RequireAuth>
                    <Suspense fallback={<AuthBootSkeleton />}>
                      <AppShell />
                    </Suspense>
                  </RequireAuth>
                }
              >
                <Route path="/overview" element={<OverviewPage />} />
                <Route path="/kb" element={<KnowledgeBasesPage />} />
                <Route path="/people" element={<PeoplePage />} />
                <Route path="/chat/:conversationId?" element={<ChatPage />} />
                <Route path="/documents" element={<DocumentsPage />} />
                <Route path="/diff/:lineageId" element={<DiffWorkbenchPage />} />
                <Route path="/playground" element={<SearchPlaygroundPage />} />
                <Route path="/tree" element={<TreeExplorerPage />} />
                <Route path="/usage" element={<UsagePage />} />
                <Route path="/benchmark" element={<BenchmarkPage />} />
                <Route path="/tree/:lineageId" element={<TreeExplorerPage />} />
                <Route path="/editor" element={<EditorPage />} />
                <Route path="/settings" element={<Navigate to="/settings/models" replace />} />
                <Route path="/settings/:tab" element={<SettingsMcpPage />} />
              </Route>
              <Route path="/401" element={<ErrorPage status={401} />} />
              <Route path="/403" element={<ErrorPage status={403} />} />
              <Route path="/404" element={<ErrorPage status={404} />} />
              <Route path="/500" element={<ErrorPage status={500} />} />
              <Route path="*" element={<ErrorPage status={404} />} />
            </Routes>
          </Suspense>
        </BrowserRouter>
      </ErrorBoundary>
      <PwaManager />
      <Toaster
        theme={theme}
        position="top-center"
        offset="max(14px, env(safe-area-inset-top))"
        visibleToasts={3}
        duration={4200}
        closeButton
        richColors
        toastOptions={{
          style: {
            minWidth: "min(320px, calc(100vw - 24px))",
            maxWidth: "min(480px, calc(100vw - 24px))",
            padding: "12px 40px 12px 16px",
            fontSize: "13.5px",
          },
          classNames: {
            toast:
              "border border-hairline-strong bg-elevated text-fg font-sans shadow-2xl rounded-xl gap-3",
            title: "text-[13.5px] font-semibold leading-snug",
            description: "text-[12px] text-fg-secondary leading-snug mt-0.5",
            actionButton:
              "!bg-accent !text-accent-fg !rounded-lg !px-3 !py-1.5 !text-xs !font-medium !cursor-pointer",
            closeButton:
              "!bg-elevated !border-hairline-strong !text-fg-secondary hover:!text-fg hover:!bg-muted !cursor-pointer",
          },
        }}
      />
    </QueryClientProvider>
  );
}

export default App;
