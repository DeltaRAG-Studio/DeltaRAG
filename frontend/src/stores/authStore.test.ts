import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "@/api/client";
import type { AuthStatusResponse } from "@/api/types";
import { useAuthStore } from "./authStore";

const tenant = {
  tenant_id: "team-a",
  name: "Team A",
  slug: "team-a",
  plan: "team",
  created_at: "2026-12-05T00:00:00Z",
} as const;

const session: AuthStatusResponse = {
  initialized: true,
  total_users: 1,
  total_tenants: 1,
  allow_open_signup: false,
  default_signup_role: "pending",
  min_password_length: 10,
  session_ttl_hours: 24,
  allowed_email_domains: ["example.org"],
  allow_workspace_creation: false,
  active_tenant: tenant,
  tenants: [tenant],
  current_user: {
    user_id: "alice",
    username: "Alice",
    email: "alice@example.org",
    role: "admin",
    tenant_id: tenant.tenant_id,
    tenant_ids: [tenant.tenant_id],
    avatar_color: "blue",
    is_active: true,
    permissions: [],
    created_at: tenant.created_at,
  },
};

afterEach(() => {
  vi.restoreAllMocks();
  useAuthStore.setState(useAuthStore.getInitialState(), true);
});

describe("auth session", () => {
  it("restores the current user, workspace and signup policy", async () => {
    vi.spyOn(api, "getAuthStatus").mockResolvedValue(session);

    await expect(useAuthStore.getState().refresh()).resolves.toEqual(session);
    expect(useAuthStore.getState()).toMatchObject({
      loaded: true,
      initialized: true,
      currentUser: session.current_user,
      activeTenant: tenant,
      allowOpenSignup: false,
      minPasswordLength: 10,
    });
  });

  it("refreshes and clears the session after logout", async () => {
    const status = vi.spyOn(api, "getAuthStatus")
      .mockResolvedValueOnce(session)
      .mockResolvedValueOnce({ ...session, current_user: null, active_tenant: null, tenants: [] });
    const logout = vi.spyOn(api, "logout").mockResolvedValue({ ok: true });

    await useAuthStore.getState().refresh();
    await useAuthStore.getState().logout();

    expect(logout).toHaveBeenCalledOnce();
    expect(status).toHaveBeenCalledTimes(2);
    expect(useAuthStore.getState()).toMatchObject({
      loaded: true,
      currentUser: null,
      activeTenant: null,
      tenants: [],
    });
  });

  it("populates demo metadata and supports one-click demo entry", async () => {
    const demoUser = {
      ...session.current_user!,
      user_id: "usr_demo_viewer",
      username: "Demo Visitor",
      email: "demo@deltarag.local",
      role: "viewer" as const,
      effective_role: "viewer" as const,
    };
    const demoInfo = {
      enabled: true,
      workspace_name: "DeltaRAG Live Demo",
      reset_interval_hours: 6,
      readonly: true,
      max_chat_turns: 30,
      max_chat_message_chars: 2000,
      allowed_benchmark_datasets: ["deltarag_core"],
    };
    vi.spyOn(api, "demoLogin").mockResolvedValue({
      user: demoUser,
      token: "demo-tok",
      demo_mode: true,
    });
    vi.spyOn(api, "getAuthStatus").mockResolvedValue({
      ...session,
      demo_mode: true,
      demo: demoInfo,
      current_user: demoUser,
    });

    const user = await useAuthStore.getState().enterDemo();
    expect(user.role).toBe("viewer");
    expect(useAuthStore.getState()).toMatchObject({
      loaded: true,
      demoMode: true,
      demoInfo,
      currentUser: demoUser,
    });
  });

  it("defaults to the prism stage and respects a platform opt-out", async () => {
    vi.spyOn(api, "getAuthStatus")
      .mockResolvedValueOnce(session)
      .mockResolvedValueOnce({ ...session, login_prism_stage: false });
    expect(useAuthStore.getState().loginPrismStage).toBe(true);
    await useAuthStore.getState().refresh();
    expect(useAuthStore.getState().loginPrismStage).toBe(true);

    await useAuthStore.getState().refresh();
    expect(useAuthStore.getState().loginPrismStage).toBe(false);
  });
});
