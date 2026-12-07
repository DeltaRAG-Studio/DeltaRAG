import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("@/stores/authStore", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/stores/authStore")>();
  const store = actual.useAuthStore;
  type State = ReturnType<typeof store.getState>;
  const useSnapshot = (select?: (state: State) => unknown) => {
    const snapshot = store.getState();
    return select ? select(snapshot) : snapshot;
  };
  return { ...actual, useAuthStore: Object.assign(useSnapshot, store) };
});

vi.mock("@/stores/workspaceStore", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/stores/workspaceStore")>();
  const store = actual.useWorkspaceStore;
  type State = ReturnType<typeof store.getState>;
  const useSnapshot = (select?: (state: State) => unknown) => {
    const snapshot = store.getState();
    return select ? select(snapshot) : snapshot;
  };
  return { ...actual, useWorkspaceStore: Object.assign(useSnapshot, store) };
});
import type { UserView } from "@/api/types";
import { api } from "@/api/client";
import { GlobalScopeBadge } from "@/components/layout/GlobalScopeBadge";
import { RbacTab } from "@/components/settings/RbacTab";
import { useAuthStore } from "@/stores/authStore";
import { useWorkspaceStore } from "@/stores/workspaceStore";
import { PlatformUsersTab } from "./PlatformUsersTab";
import { adminUsersQueryKey } from "./useAdminUsers";
import { setSimActor, withSimDirectory } from "./platformUsersHarness";
import { tenantMutations, tenantQueryKey } from "./tenantDirectory";

const initialAuth = useAuthStore.getState();
const initialWorkspace = useWorkspaceStore.getState();

function person(partial: Partial<UserView> & Pick<UserView, "user_id" | "role">): UserView {
  return {
    email: "user@deltarag.dev",
    username: "User",
    tenant_id: "default",
    tenant_ids: ["default"],
    avatar_color: "#18181b",
    is_active: true,
    permissions: [],
    created_at: "2026-01-01T00:00:00Z",
    ...partial,
  };
}

function renderTab(node: ReactNode, client: QueryClient) {
  return renderToStaticMarkup(<QueryClientProvider client={client}>{node}</QueryClientProvider>);
}

describe.sequential("platform users directory", () => {
  afterEach(() => {
    useAuthStore.setState(initialAuth, true);
    useWorkspaceStore.setState(initialWorkspace, true);
  });

  it("lists, creates, renames, and deletes tenants against an isolated directory", async () => {
    await withSimDirectory(async () => {
      setSimActor("member");
      await expect(tenantMutations.create("Blocked", "team")).rejects.toMatchObject({ status: 403 });
      setSimActor("anonymous");
      await expect(tenantMutations.remove("default")).rejects.toMatchObject({ status: 401 });
      setSimActor("admin");

      const created = await tenantMutations.create("Research Lab", "enterprise");
      const renamed = await tenantMutations.update(created.tenant_id, "Research Lab Renamed", "team");
      expect(renamed.plan).toBe("team");
      const listed = await api.listTenants();
      expect(listed.map((item) => item.name)).toEqual(["Acme Core", "Research Lab Renamed"]);
      await expect(tenantMutations.remove("default")).rejects.toMatchObject({ status: 400 });
      expect((await api.listTenants()).some((item) => item.tenant_id === "default")).toBe(true);
      const bob = await api.createAdminUser({
        email: "bob@deltarag.dev",
        username: "Bob Member",
        password: "password123",
        role: "member",
        tenant_ids: ["default"],
      });
      expect(bob.username).toBe("Bob Member");

      useWorkspaceStore.setState({ locale: "en" });
      useAuthStore.setState({
        loaded: true,
        initialized: true,
        demoMode: false,
        currentUser: person({ user_id: "usr_admin", role: "admin", username: "Alice Admin", email: "alice@deltarag.dev" }),
        tenants: listed,
        activeTenant: listed[0],
      });
      const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
      await client.prefetchQuery({ queryKey: tenantQueryKey("usr_admin"), queryFn: api.listTenants });
      await client.prefetchQuery({ queryKey: adminUsersQueryKey("usr_admin"), queryFn: api.listAdminUsers });
      const html = renderTab(<PlatformUsersTab />, client);
      expect(html).toContain("Acme Core");
      expect(html).toContain("Research Lab Renamed");
      expect(html).toContain("team");
      expect(html).toContain("2 members · 1 KBs");
      expect(html).toContain("Alice Admin");
      expect(html).toContain("Bob Member");
      expect(html).toContain("Create tenant");
      expect(html).not.toContain("Invite members");
      expect(html).not.toContain('data-testid="workspace-invites"');
      expect(html.match(/aria-label="Delete workspace"/g)?.length).toBe(1);

      await tenantMutations.remove(created.tenant_id);
      await client.prefetchQuery({ queryKey: tenantQueryKey("usr_admin"), queryFn: api.listTenants });
      const afterDelete = renderTab(<PlatformUsersTab />, client);
      expect(afterDelete).not.toContain("Research Lab Renamed");
      expect(afterDelete).not.toContain('aria-label="Delete workspace"');
    });
  });

  it("keeps workspace invites on teams and the global badge off the tenant switcher", () => {
    useWorkspaceStore.setState({ locale: "zh" });
    useAuthStore.setState({
      loaded: true,
      initialized: true,
      demoMode: false,
      currentUser: person({
        user_id: "usr_ws",
        role: "member",
        effective_role: "admin",
        username: "Wes",
        tenant_roles: { default: "admin" },
      }),
      activeTenant: {
        tenant_id: "default",
        name: "Acme Core",
        slug: "default",
        plan: "personal",
        created_at: "2026-01-01T00:00:00Z",
      },
      tenants: [],
    });
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    client.setQueryData(tenantQueryKey("usr_admin"), []);
    client.setQueryData(adminUsersQueryKey("usr_admin"), []);
    const teams = renderTab(<RbacTab />, client);
    expect(teams).toContain("邀请成员");
    expect(teams).toContain('data-testid="workspace-invites"');
    expect(teams).not.toContain("新建租户");

    useAuthStore.setState({
      currentUser: person({ user_id: "usr_admin", role: "admin", username: "Alice" }),
    });
    const adminTeams = renderTab(<RbacTab />, client);
    expect(adminTeams).toContain("邀请成员");
    expect(adminTeams).toContain("新建租户");

    const badge = renderToStaticMarkup(<GlobalScopeBadge variant="header" />);
    const sidebar = renderToStaticMarkup(<GlobalScopeBadge variant="sidebar" />);
    expect(badge).toContain("所有DeltaRAG");
    expect(sidebar).toContain("所有DeltaRAG");
    expect(badge).not.toContain("<button");
    expect(sidebar).not.toContain("<button");
  });
});
