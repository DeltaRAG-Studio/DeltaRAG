import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useEffect } from "react";
import { BrowserRouter, Navigate, Route, Routes, useNavigate } from "react-router-dom";
import { Toaster } from "sonner";
import { AppShell } from "@/components/layout/AppShell";
import { applyLocaleToDom } from "@/i18n";
import { ChatPage } from "@/pages/ChatPage";
import { DiffWorkbenchPage } from "@/pages/DiffWorkbenchPage";
import { DocumentsPage } from "@/pages/DocumentsPage";
import { LandingPage } from "@/pages/LandingPage";
import { OverviewPage } from "@/pages/OverviewPage";
import { SearchPlaygroundPage } from "@/pages/SearchPlaygroundPage";
import { SettingsMcpPage } from "@/pages/SettingsMcpPage";
import { TreeExplorerPage } from "@/pages/TreeExplorerPage";
import { registerGlobalNavigate } from "@/stores/chatStreamStore";
import { useWorkspaceStore } from "@/stores/workspaceStore";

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

export function App() {
  const theme = useWorkspaceStore((s) => s.theme);
  const locale = useWorkspaceStore((s) => s.locale);

  useEffect(() => {
    applyLocaleToDom(locale);
  }, [locale]);

  return (
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <GlobalNavBridge />
        <Routes>
          <Route path="/" element={<LandingPage />} />
          <Route element={<AppShell />}>
            <Route path="/overview" element={<OverviewPage />} />
            <Route path="/chat" element={<ChatPage />} />
            <Route path="/documents" element={<DocumentsPage />} />
            <Route path="/diff/:lineageId" element={<DiffWorkbenchPage />} />
            <Route path="/playground" element={<SearchPlaygroundPage />} />
            <Route path="/tree" element={<TreeExplorerPage />} />
            <Route path="/tree/:lineageId" element={<TreeExplorerPage />} />
            <Route path="/settings" element={<SettingsMcpPage />} />
          </Route>
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </BrowserRouter>
      <Toaster
        theme={theme}
        position="top-center"
        offset="18px"
        visibleToasts={3}
        duration={3600}
        richColors
        toastOptions={{
          style: {
            minWidth: "320px",
            maxWidth: "480px",
            padding: "12px 16px",
            fontSize: "13.5px",
          },
          classNames: {
            toast:
              "border border-hairline-strong bg-elevated text-fg font-sans shadow-2xl rounded-xl gap-3",
            title: "text-[13.5px] font-semibold leading-snug",
            description: "text-[12px] text-fg-secondary leading-snug mt-0.5",
            actionButton:
              "!bg-accent !text-accent-fg !rounded-lg !px-3 !py-1.5 !text-xs !font-medium !cursor-pointer",
          },
        }}
      />
    </QueryClientProvider>
  );
}

export default App;
