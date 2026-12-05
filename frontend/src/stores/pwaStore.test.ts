import { afterEach, describe, expect, it, vi } from "vitest";
import { usePwaStore, type BeforeInstallPromptEvent } from "./pwaStore";

afterEach(() => {
  vi.restoreAllMocks();
  usePwaStore.setState(usePwaStore.getInitialState(), true);
});

describe("pwaStore", () => {
  it("invokes deferred beforeinstallprompt and clears it after user choice", async () => {
    const prompt = vi.fn().mockResolvedValue(undefined);
    const fakeEvent = {
      platforms: ["web"],
      prompt,
      userChoice: Promise.resolve({ outcome: "accepted" as const, platform: "web" }),
    } as unknown as BeforeInstallPromptEvent;

    usePwaStore.setState({ isStandalone: false, deferredPrompt: fakeEvent });

    await expect(usePwaStore.getState().promptInstall()).resolves.toBe("accepted");
    expect(prompt).toHaveBeenCalledOnce();
    expect(usePwaStore.getState().deferredPrompt).toBeNull();
  });

  it("opens iOS Add-to-Home-Screen guide on iOS Safari when no native prompt is present", async () => {
    usePwaStore.setState({
      isStandalone: false,
      isIosSafari: true,
      deferredPrompt: null,
      iosGuideOpen: false,
    });

    await expect(usePwaStore.getState().promptInstall()).resolves.toBe("ios-guide");
    expect(usePwaStore.getState().iosGuideOpen).toBe(true);
  });

  it("returns unavailable when already running in standalone display mode", async () => {
    usePwaStore.setState({ isStandalone: true, isIosSafari: true });

    await expect(usePwaStore.getState().promptInstall()).resolves.toBe("unavailable");
    expect(usePwaStore.getState().iosGuideOpen).toBe(false);
  });

  it("posts SKIP_WAITING to the waiting service worker and clears state", () => {
    const postMessage = vi.fn();
    const fakeWorker = { postMessage } as unknown as ServiceWorker;

    usePwaStore.setState({ waitingWorker: fakeWorker });
    usePwaStore.getState().applyUpdate();

    expect(postMessage).toHaveBeenCalledWith({ type: "SKIP_WAITING" });
    expect(usePwaStore.getState().waitingWorker).toBeNull();
  });
});
