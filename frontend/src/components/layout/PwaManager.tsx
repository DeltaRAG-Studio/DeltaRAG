import { PlusSquare, Share, WifiOff } from "lucide-react";
import { useEffect, useRef } from "react";
import { toast } from "sonner";
import {
  Button,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/primitives";
import { useI18n } from "@/i18n";
import {
  detectStandalone,
  usePwaStore,
  type BeforeInstallPromptEvent,
} from "@/stores/pwaStore";

export function OfflineBanner() {
  const { t } = useI18n();
  const isOnline = usePwaStore((s) => s.isOnline);
  if (isOnline) return null;

  return (
    <div
      role="status"
      aria-live="polite"
      className="flex items-center justify-center gap-2 border-b border-delta-inserted/35 bg-delta-inserted/12 px-3 py-1.5 text-[11.5px] font-medium text-delta-inserted"
    >
      <WifiOff className="h-3.5 w-3.5 shrink-0" />
      <span className="truncate">{t("pwa.offlineBanner")}</span>
    </div>
  );
}

export function PwaManager() {
  const { t } = useI18n();
  const {
    iosGuideOpen,
    setIosGuideOpen,
    setOnline,
    setStandalone,
    setDeferredPrompt,
    setWaitingWorker,
    waitingWorker,
    applyUpdate,
  } = usePwaStore();
  const updateToastShownRef = useRef<ServiceWorker | null>(null);

  // Network online/offline + PWA install prompt + display-mode listeners
  useEffect(() => {
    const onOnline = () => setOnline(true);
    const onOffline = () => setOnline(false);

    const onBeforeInstallPrompt = (e: Event) => {
      e.preventDefault();
      setDeferredPrompt(e as BeforeInstallPromptEvent);
    };

    const onAppInstalled = () => {
      setDeferredPrompt(null);
      setStandalone(true);
      toast.success(t("pwa.installedToast"));
    };

    const mqStandalone = window.matchMedia?.("(display-mode: standalone)");
    const onDisplayModeChange = () => setStandalone(detectStandalone());

    window.addEventListener("online", onOnline);
    window.addEventListener("offline", onOffline);
    window.addEventListener("beforeinstallprompt", onBeforeInstallPrompt);
    window.addEventListener("appinstalled", onAppInstalled);
    mqStandalone?.addEventListener?.("change", onDisplayModeChange);

    return () => {
      window.removeEventListener("online", onOnline);
      window.removeEventListener("offline", onOffline);
      window.removeEventListener("beforeinstallprompt", onBeforeInstallPrompt);
      window.removeEventListener("appinstalled", onAppInstalled);
      mqStandalone?.removeEventListener?.("change", onDisplayModeChange);
    };
  }, [setDeferredPrompt, setOnline, setStandalone, t]);

  // Register Service Worker in production builds (never interfere with Vite HMR in dev)
  useEffect(() => {
    if (!import.meta.env.PROD) return;
    if (typeof navigator === "undefined" || !("serviceWorker" in navigator)) return;

    let refreshing = false;
    const onControllerChange = () => {
      if (refreshing) return;
      refreshing = true;
      window.location.reload();
    };
    navigator.serviceWorker.addEventListener("controllerchange", onControllerChange);

    const register = async () => {
      try {
        const reg = await navigator.serviceWorker.register("/sw.js", { scope: "/" });
        if (reg.waiting && navigator.serviceWorker.controller) {
          setWaitingWorker(reg.waiting);
        }
        reg.addEventListener("updatefound", () => {
          const installing = reg.installing;
          if (!installing) return;
          installing.addEventListener("statechange", () => {
            if (installing.state === "installed" && navigator.serviceWorker.controller) {
              setWaitingWorker(installing);
            }
          });
        });
      } catch {
        // Ignore SW registration failure on unsupported/insecure origins
      }
    };

    void register();

    return () => {
      navigator.serviceWorker.removeEventListener("controllerchange", onControllerChange);
    };
  }, [setWaitingWorker]);

  // Notify user gracefully when a newer PWA client is waiting to activate
  useEffect(() => {
    if (!waitingWorker || updateToastShownRef.current === waitingWorker) return;
    updateToastShownRef.current = waitingWorker;
    toast.info(t("pwa.updateTitle"), {
      description: t("pwa.updateDesc"),
      duration: 15_000,
      action: {
        label: t("pwa.updateAction"),
        onClick: () => applyUpdate(),
      },
    });
  }, [waitingWorker, applyUpdate, t]);

  return (
    <Dialog open={iosGuideOpen} onOpenChange={setIosGuideOpen}>
      <DialogContent className="max-w-sm rounded-2xl">
        <DialogHeader>
          <DialogTitle>{t("pwa.iosGuideTitle")}</DialogTitle>
          <DialogDescription>{t("pwa.iosGuideDesc")}</DialogDescription>
        </DialogHeader>
        <ol className="space-y-3 text-xs leading-relaxed text-fg-secondary">
          <li className="flex items-start gap-2.5 rounded-xl border border-hairline bg-sidebar/50 p-3">
            <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-lg bg-card border border-hairline text-fg">
              <Share className="h-3.5 w-3.5" />
            </span>
            <span>{t("pwa.iosStep1")}</span>
          </li>
          <li className="flex items-start gap-2.5 rounded-xl border border-hairline bg-sidebar/50 p-3">
            <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-lg bg-card border border-hairline text-fg">
              <PlusSquare className="h-3.5 w-3.5" />
            </span>
            <span>{t("pwa.iosStep2")}</span>
          </li>
        </ol>
        <div className="mt-4 flex justify-end">
          <Button variant="primary" size="sm" onClick={() => setIosGuideOpen(false)}>
            {t("pwa.gotIt")}
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}
