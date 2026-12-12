import { create } from "zustand";
import { api } from "@/api/client";
import type { AuthStatusResponse, DemoStatusInfo, TenantView, UserView } from "@/api/types";
import { readAccessBlock, type AccessBlock } from "@/components/access/accessBlock";

export const DEFAULT_LOGIN_PRISM_STAGE = true;

interface AuthState {
  loaded: boolean;
  initialized: boolean;
  demoMode: boolean;
  demoInfo: DemoStatusInfo | null;
  loginPrismStage: boolean;
  allowOpenSignup: boolean;
  defaultSignupRole: "member" | "viewer" | "pending";
  minPasswordLength: number;
  sessionTtlHours: number;
  allowedEmailDomains: string[];
  allowWorkspaceCreation: boolean;
  currentUser: UserView | null;
  activeTenant: TenantView | null;
  tenants: TenantView[];
  accessBlock: AccessBlock | null;
  platformContactEmail: string | null;
  appealContactUserId: string;
  totalUsers: number;
  totalTenants: number;

  refresh: () => Promise<AuthStatusResponse | null>;
  setLoginPrismStage: (enabled: boolean) => void;
  enterDemo: () => Promise<UserView>;
  logout: () => Promise<void>;
  switchTenant: (tenantId: string) => Promise<void>;
}

export const useAuthStore = create<AuthState>((set, get) => ({
  loaded: false,
  initialized: false,
  demoMode: false,
  demoInfo: null,
  loginPrismStage: DEFAULT_LOGIN_PRISM_STAGE,
  allowOpenSignup: true,
  defaultSignupRole: "member",
  minPasswordLength: 6,
  sessionTtlHours: 168,
  allowedEmailDomains: [],
  allowWorkspaceCreation: true,
  currentUser: null,
  activeTenant: null,
  tenants: [],
  accessBlock: null,
  platformContactEmail: null,
  appealContactUserId: "",
  totalUsers: 0,
  totalTenants: 1,

  refresh: async () => {
    try {
      const st = await api.getAuthStatus();
      set({
        loaded: true,
        initialized: st.initialized,
        demoMode: Boolean(st.demo_mode),
        demoInfo: st.demo ?? null,
        loginPrismStage: st.login_prism_stage ?? DEFAULT_LOGIN_PRISM_STAGE,
        allowOpenSignup: st.allow_open_signup,
        defaultSignupRole: st.default_signup_role,
        minPasswordLength: st.min_password_length ?? 6,
        sessionTtlHours: st.session_ttl_hours ?? 168,
        allowedEmailDomains: st.allowed_email_domains ?? [],
        allowWorkspaceCreation: st.allow_workspace_creation ?? true,
        currentUser: st.current_user,
        activeTenant: st.active_tenant,
        tenants: st.tenants,
        accessBlock: readAccessBlock(st.access_block),
        platformContactEmail: st.platform_contact_email || null,
        appealContactUserId: st.appeal_contact_user_id || "",
        totalUsers: st.total_users,
        totalTenants: st.total_tenants,
      });
      return st;
    } catch {
      set({ loaded: true });
      return null;
    }
  },

  setLoginPrismStage: (enabled: boolean) => set({ loginPrismStage: enabled }),

  enterDemo: async () => {
    const res = await api.demoLogin();
    await get().refresh();
    return res.user;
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
