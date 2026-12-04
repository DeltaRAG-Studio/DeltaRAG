import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useEffect } from "react";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { Toaster } from "sonner";
import { AppShell } from "@/components/layout/AppShell";
import { applyLocaleToDom } from "@/i18n";
import { ChatPage } from "@/pages/ChatPage";
import { DiffWorkbenchPage } from "@/pages/DiffWorkbenchPage";
import { DocumentsPage } from "@/pages/DocumentsPage";
import { OverviewPage } from "@/pages/OverviewPage";
import { SearchPlaygroundPage } from "@/pages/SearchPlaygroundPage";
import { SettingsMcpPage } from "@/pages/SettingsMcpPage";
import { TreeExplorerPage } from "@/pages/TreeExplorerPage";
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

export function App() {
  const theme = useWorkspaceStore((s) => s.theme);
  const locale = useWorkspaceStore((s) => s.locale);

  useEffect(() => {
    applyLocaleToDom(locale);
  }, [locale]);

  return (
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <Routes>
          <Route element={<AppShell />}>
            <Route path="/" element={<OverviewPage />} />
            <Route path="/chat" element={<ChatPage />} />
            <Route path="/documents" element={<DocumentsPage />} />
            <Route path="/diff/:lineageId" element={<DiffWorkbenchPage />} />
            <Route path="/playground" element={<SearchPlaygroundPage />} />
            <Route path="/tree" element={<TreeExplorerPage />} />
            <Route path="/tree/:lineageId" element={<TreeExplorerPage />} />
            <Route path="/settings" element={<SettingsMcpPage />} />
            <Route path="*" element={<Navigate to="/" replace />} />
          </Route>
        </Routes>
      </BrowserRouter>
      <Toaster
        theme={theme}
        position="top-right"
        offset="56px"
        visibleToasts={3}
        duration={2600}
        toastOptions={{
          style: {
            width: "fit-content",
            maxWidth: "300px",
            padding: "8px 12px",
            fontSize: "12px",
            minHeight: "unset",
          },
          classNames: {
            toast:
              "border border-hairline-strong bg-elevated text-fg font-sans shadow-md rounded-lg gap-2",
            title: "text-[12px] font-medium leading-snug",
            description: "text-[11px] text-fg-muted leading-snug",
          },
        }}
      />
    </QueryClientProvider>
  );
}

export default App;
