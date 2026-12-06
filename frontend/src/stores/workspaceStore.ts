import { create } from "zustand";

export type ThemePreference = "system" | "light" | "dark";
export type LocalePreference = "system" | "zh" | "en";

function readBool(key: string, fallback: boolean): boolean {
  try {
    const raw = localStorage.getItem(key);
    if (raw === "true") return true;
    if (raw === "false") return false;
  } catch {
    // ignore storage errors
  }
  return fallback;
}

function writeBool(key: string, val: boolean) {
  try {
    localStorage.setItem(key, String(val));
  } catch {
    // ignore storage errors
  }
}

function getInitialTheme(): ThemePreference {
  try {
    const saved = localStorage.getItem("deltarag-theme");
    if (saved === "light" || saved === "dark" || saved === "system") return saved;
  } catch {
    // ignore storage errors
  }
  return "system";
}

function getInitialLocale(): LocalePreference {
  try {
    const saved = localStorage.getItem("deltarag-locale");
    if (saved === "zh" || saved === "en" || saved === "system") return saved;
  } catch {
    // ignore storage errors
  }
  return "system";
}

function getInitialCollection(): string {
  try {
    const saved = localStorage.getItem("deltarag-active-collection");
    if (saved && saved.trim()) return saved;
  } catch {
    // ignore
  }
  return "default";
}

export function applyThemeToDom(pref: ThemePreference) {
  const dark =
    pref === "dark" ||
    (pref === "system" && window.matchMedia("(prefers-color-scheme: dark)").matches);
  document.documentElement.classList.toggle("dark", dark);
  const themeMeta = document.getElementById("deltarag-theme-color");
  if (themeMeta) {
    themeMeta.setAttribute("content", dark ? "#0d0e11" : "#f8fafd");
  }
}

interface WorkspaceState {
  activeCollection: string;
  setActiveCollection: (name: string) => void;

  theme: ThemePreference;
  setTheme: (theme: ThemePreference) => void;

  locale: LocalePreference;
  setLocale: (locale: LocalePreference) => void;

  sidebarCollapsed: boolean;
  toggleSidebar: () => void;

  chatHistoryOpen: boolean;
  setChatHistoryOpen: (open: boolean) => void;

  navChatListOpen: boolean;
  setNavChatListOpen: (open: boolean) => void;

  chatJumpRailOpen: boolean;
  setChatJumpRailOpen: (open: boolean) => void;

  experimentalLoginPrism: boolean;
  setExperimentalLoginPrism: (enabled: boolean) => void;

  commandOpen: boolean;
  setCommandOpen: (open: boolean) => void;

  uploadOpen: boolean;
  uploadPresetExternalId: string | null;
  uploadPresetTitle: string | null;
  openUploadModal: (externalId?: string | null, title?: string | null) => void;
  closeUploadModal: () => void;

  tourOpen: boolean;
  openTour: () => void;
  closeTour: () => void;
}

export const useWorkspaceStore = create<WorkspaceState>((set) => ({
  activeCollection: getInitialCollection(),
  setActiveCollection: (name) => {
    try {
      localStorage.setItem("deltarag-active-collection", name);
    } catch {
      // ignore
    }
    set({ activeCollection: name });
  },

  theme: getInitialTheme(),
  setTheme: (theme) => {
    try {
      localStorage.setItem("deltarag-theme", theme);
    } catch {
      // ignore
    }
    applyThemeToDom(theme);
    set({ theme });
  },

  locale: getInitialLocale(),
  setLocale: (locale) => {
    try {
      localStorage.setItem("deltarag-locale", locale);
    } catch {
      // ignore
    }
    set({ locale });
  },

  sidebarCollapsed: readBool("deltarag-sidebar-collapsed", false),
  toggleSidebar: () =>
    set((s) => {
      const next = !s.sidebarCollapsed;
      writeBool("deltarag-sidebar-collapsed", next);
      return { sidebarCollapsed: next };
    }),

  chatHistoryOpen: readBool("deltarag-chat-history-open", true),
  setChatHistoryOpen: (open) => {
    writeBool("deltarag-chat-history-open", open);
    set({ chatHistoryOpen: open });
  },

  navChatListOpen: readBool("deltarag-nav-chat-list-open", true),
  setNavChatListOpen: (open) => {
    writeBool("deltarag-nav-chat-list-open", open);
    set({ navChatListOpen: open });
  },

  chatJumpRailOpen: readBool("deltarag-chat-jump-open", false),
  setChatJumpRailOpen: (open) => {
    writeBool("deltarag-chat-jump-open", open);
    set({ chatJumpRailOpen: open });
  },

  experimentalLoginPrism: readBool("deltarag-exp-login-prism", false),
  setExperimentalLoginPrism: (enabled) => {
    writeBool("deltarag-exp-login-prism", enabled);
    set({ experimentalLoginPrism: enabled });
  },

  commandOpen: false,
  setCommandOpen: (open) => set({ commandOpen: open }),

  uploadOpen: false,
  uploadPresetExternalId: null,
  uploadPresetTitle: null,
  openUploadModal: (externalId = null, title = null) =>
    set({
      uploadOpen: true,
      uploadPresetExternalId: externalId,
      uploadPresetTitle: title,
    }),
  closeUploadModal: () =>
    set({
      uploadOpen: false,
      uploadPresetExternalId: null,
      uploadPresetTitle: null,
    }),

  tourOpen: false,
  openTour: () => set({ tourOpen: true }),
  closeTour: () => set({ tourOpen: false }),
}));
