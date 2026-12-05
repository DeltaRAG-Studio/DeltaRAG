import { create } from "zustand";

export interface BeforeInstallPromptEvent extends Event {
  readonly platforms: string[];
  readonly userChoice: Promise<{ outcome: "accepted" | "dismissed"; platform: string }>;
  prompt(): Promise<void>;
}

export function detectStandalone(): boolean {
  if (typeof window === "undefined") return false;
  const nav = window.navigator as Navigator & { standalone?: boolean };
  if (nav.standalone === true) return true;
  if (typeof window.matchMedia === "function") {
    return (
      window.matchMedia("(display-mode: standalone)").matches ||
      window.matchMedia("(display-mode: window-controls-overlay)").matches
    );
  }
  return false;
}

export function detectIosSafari(): boolean {
  if (typeof window === "undefined") return false;
  const ua = window.navigator.userAgent || "";
  const isIos =
    /iPad|iPhone|iPod/.test(ua) ||
    (window.navigator.platform === "MacIntel" && window.navigator.maxTouchPoints > 1);
  const isWebkit = /WebKit/i.test(ua);
  const isOtherIosBrowser = /CriOS|FxiOS|EdgiOS|OPiOS/i.test(ua);
  return isIos && isWebkit && !isOtherIosBrowser;
}

interface PwaState {
  isOnline: boolean;
  isStandalone: boolean;
  isIosSafari: boolean;
  deferredPrompt: BeforeInstallPromptEvent | null;
  waitingWorker: ServiceWorker | null;
  iosGuideOpen: boolean;

  setOnline: (online: boolean) => void;
  setStandalone: (standalone: boolean) => void;
  setDeferredPrompt: (event: BeforeInstallPromptEvent | null) => void;
  setWaitingWorker: (worker: ServiceWorker | null) => void;
  setIosGuideOpen: (open: boolean) => void;

  /** Triggers native install prompt on Chromium, or opens the iOS Add-to-Home-Screen guide on Safari */
  promptInstall: () => Promise<"accepted" | "dismissed" | "ios-guide" | "unavailable">;
  /** Sends SKIP_WAITING to the waiting Service Worker so the app activates the update */
  applyUpdate: () => void;
}

export const usePwaStore = create<PwaState>((set, get) => ({
  isOnline: typeof navigator !== "undefined" ? navigator.onLine : true,
  isStandalone: detectStandalone(),
  isIosSafari: detectIosSafari(),
  deferredPrompt: null,
  waitingWorker: null,
  iosGuideOpen: false,

  setOnline: (isOnline) => set({ isOnline }),
  setStandalone: (isStandalone) => set({ isStandalone }),
  setDeferredPrompt: (deferredPrompt) => set({ deferredPrompt }),
  setWaitingWorker: (waitingWorker) => set({ waitingWorker }),
  setIosGuideOpen: (iosGuideOpen) => set({ iosGuideOpen }),

  promptInstall: async () => {
    const { deferredPrompt, isStandalone, isIosSafari } = get();
    if (isStandalone) return "unavailable";

    if (deferredPrompt) {
      await deferredPrompt.prompt();
      const choice = await deferredPrompt.userChoice;
      set({ deferredPrompt: null });
      return choice.outcome;
    }

    if (isIosSafari) {
      set({ iosGuideOpen: true });
      return "ios-guide";
    }

    return "unavailable";
  },

  applyUpdate: () => {
    const worker = get().waitingWorker;
    if (!worker) return;
    worker.postMessage({ type: "SKIP_WAITING" });
    set({ waitingWorker: null });
  },
}));
