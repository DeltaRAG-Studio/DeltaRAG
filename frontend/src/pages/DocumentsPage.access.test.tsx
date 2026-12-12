import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router-dom";
import { expect, it, vi } from "vitest";
import { DocumentsPage } from "./DocumentsPage";

const auth = vi.hoisted(() => ({
  loaded: true,
  initialized: true,
  demoMode: false,
  currentUser: { role: "member", effective_role: "member", permissions: ["docs:write"] },
}));
vi.mock("@/stores/authStore", () => ({
  useAuthStore: (select: (state: typeof auth) => unknown) => select(auth),
}));
vi.mock("@/stores/workspaceStore", () => ({
  useWorkspaceStore: () => ({ activeCollection: "default" }),
}));
vi.mock("@/i18n", () => ({ useI18n: () => ({ t: (key: string) => key }) }));
vi.mock("@/components/documents/DocumentReaderPanel", () => ({ DocumentPreviewDrawer: () => null }));
vi.mock("@/components/documents/DatabaseVisualization", () => ({ DatabaseVisualization: () => null }));

it.each([
  ["member", ["docs:write"], 0],
  ["admin", ["docs:write", "settings:write"], 2],
] as const)("shows the correct mobile and desktop actions for a workspace %s", (role, permissions, count) => {
  auth.currentUser = { role: "member", effective_role: role, permissions: [...permissions] };
  const client = new QueryClient();
  client.setQueryData(["documents", "default"], [{
    lineage_id: "doc", external_id: "guide.md", title: "Guide", source_format: "md",
    current_version: 1, is_deleted: false, updated_at: "2026-01-01T00:00:00Z",
    active_text_chunks: 1, active_visual_chunks: 0, active_toc: [], page_fingerprints: {},
  }]);
  const html = renderToStaticMarkup(
    <QueryClientProvider client={client}>
      <MemoryRouter><DocumentsPage /></MemoryRouter>
    </QueryClientProvider>,
  );
  expect(html.match(/aria-label="docs.actionArchive"/g) ?? []).toHaveLength(2);
  expect(html.match(/aria-label="docs.actionDelete"/g) ?? []).toHaveLength(count);
});
