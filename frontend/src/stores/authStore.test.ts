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
});
