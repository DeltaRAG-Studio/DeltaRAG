import { useEffect } from "react";
import { UPDATE_CHECK_INTERVAL_MS, useUpdateStore } from "@/stores/updateStore";

/** Polls GitHub once an hour while Studio stays open and opens the update notes dialog on new releases. */
export function useUpdateWatcher() {
  const autoCheck = useUpdateStore((state) => state.autoCheck);

  useEffect(() => {
    if (!autoCheck) return;
    let cancelled = false;

    const run = async () => {
      const result = await useUpdateStore.getState().checkNow();
      if (cancelled || !result) return;
      const state = useUpdateStore.getState();
      if (!state.shouldNotify(result)) return;
      state.markNotified(result.latest_version);
      state.setDialogOpen(true);
    };

    void run();
    const timer = window.setInterval(() => {
      void run();
    }, UPDATE_CHECK_INTERVAL_MS);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [autoCheck]);
}
