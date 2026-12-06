import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { APP_VERSION } from "@/components/settings/aboutContent";

const { checkUpdate } = vi.hoisted(() => ({ checkUpdate: vi.fn() }));
vi.mock("@/api/client", () => ({ api: { checkUpdate } }));

const release = {
  status: "ok",
  current_version: APP_VERSION,
  latest_version: "9.0.0",
  release_tag: "v9.0.0",
  release_body: "### Added\n- Available before upgrading",
  has_update: true,
  release_url: "https://github.com/DeltaRAG-Studio/DeltaRAG/releases/tag/v9.0.0",
};

describe("available release notes", () => {
  beforeEach(() => {
    vi.resetModules();
    checkUpdate.mockReset();
    const values = new Map<string, string>();
    vi.stubGlobal("localStorage", {
      getItem: (key: string) => values.get(key) ?? null,
      setItem: (key: string, value: string) => values.set(key, value),
    });
  });
  afterEach(() => vi.unstubAllGlobals());

  it("keeps known notes through dismissal, a failed poll and reload", async () => {
    checkUpdate.mockResolvedValueOnce(release).mockResolvedValueOnce({ status: "error" });
    const { useUpdateStore } = await import("./updateStore");
    await useUpdateStore.getState().checkNow({ force: true });
    useUpdateStore.getState().dismissVersion(release.latest_version);
    await useUpdateStore.getState().checkNow({ force: true });
    expect(useUpdateStore.getState().availableRelease?.release_body).toBe(release.release_body);

    vi.resetModules();
    const fresh = (await import("./updateStore")).useUpdateStore;
    expect(fresh.getState().availableRelease?.release_body).toBe(release.release_body);
  });

  it("ignores cached notes recorded by an older installed version", async () => {
    localStorage.setItem("deltarag-available-release", JSON.stringify({ ...release, current_version: "0.1.0" }));
    const { useUpdateStore } = await import("./updateStore");
    expect(useUpdateStore.getState().availableRelease).toBeNull();
  });
});
