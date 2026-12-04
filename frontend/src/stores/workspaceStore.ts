import { create } from "zustand";

export type ThemePreference = "system" | "light" | "dark";
export type LocalePreference = "system" | "zh" | "en";

interface WorkspaceState {
  activeCollection: string;
  setActiveCollection: (name: string) => void;

  theme: ThemePreference;
  setTheme: (theme: ThemePreference) => void;

  locale: LocalePreference;
  setLocale: (locale: LocalePreference) => void;

  sidebarCollapsed: boolean;
  toggleSidebar: () => void;

  commandOpen: boolean;
  setCommandOpen: (open: boolean) => void;

  uploadOpen: boolean;
  uploadPresetExternalId: string | null;
  uploadPresetTitle: string | null;
  openUploadModal: (externalId?: string | null, title?: string | null) => void;
  closeUploadModal: () => void;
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

export function applyThemeToDom(pref: ThemePreference) {
  const dark =
    pref === "dark" ||
    (pref === "system" && window.matchMedia("(prefers-color-scheme: dark)").matches);
  document.documentElement.classList.toggle("dark", dark);
}

export const useWorkspaceStore = create<WorkspaceState>((set) => ({
  activeCollection: "default",
  setActiveCollection: (name) => set({ activeCollection: name }),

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

  sidebarCollapsed: false,
  toggleSidebar: () => set((s) => ({ sidebarCollapsed: !s.sidebarCollapsed })),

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
}));
