import { create } from "zustand";
import { api } from "@/api/client";
import type { AuthStatusResponse, TenantView, UserView } from "@/api/types";

interface AuthState {
  loaded: boolean;
  initialized: boolean;
  allowOpenSignup: boolean;
  defaultSignupRole: "member" | "viewer" | "pending";
  minPasswordLength: number;
  sessionTtlHours: number;
  allowedEmailDomains: string[];
  allowWorkspaceCreation: boolean;
  currentUser: UserView | null;
  activeTenant: TenantView | null;
  tenants: TenantView[];
  totalUsers: number;
  totalTenants: number;

  refresh: () => Promise<AuthStatusResponse | null>;
  logout: () => Promise<void>;
  switchTenant: (tenantId: string) => Promise<void>;
}

export const useAuthStore = create<AuthState>((set, get) => ({
  loaded: false,
  initialized: false,
  allowOpenSignup: true,
  defaultSignupRole: "member",
  minPasswordLength: 6,
  sessionTtlHours: 168,
  allowedEmailDomains: [],
  allowWorkspaceCreation: true,
  currentUser: null,
  activeTenant: null,
  tenants: [],
  totalUsers: 0,
  totalTenants: 1,

  refresh: async () => {
    try {
      const st = await api.getAuthStatus();
      set({
        loaded: true,
        initialized: st.initialized,
        allowOpenSignup: st.allow_open_signup,
        defaultSignupRole: st.default_signup_role,
        minPasswordLength: st.min_password_length ?? 6,
        sessionTtlHours: st.session_ttl_hours ?? 168,
        allowedEmailDomains: st.allowed_email_domains ?? [],
        allowWorkspaceCreation: st.allow_workspace_creation ?? true,
        currentUser: st.current_user,
        activeTenant: st.active_tenant,
        tenants: st.tenants,
        totalUsers: st.total_users,
        totalTenants: st.total_tenants,
      });
      return st;
    } catch {
      set({ loaded: true });
      return null;
    }
  },

  logout: async () => {
    try {
      await api.logout();
    } finally {
      await get().refresh();
    }
  },

  switchTenant: async (tenantId: string) => {
    const res = await api.switchTenant(tenantId);
    set({ activeTenant: res.active_tenant });
    await get().refresh();
  },
}));
