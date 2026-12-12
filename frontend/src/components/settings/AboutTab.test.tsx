import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { AboutTab } from "./AboutTab";

const auth = vi.hoisted(() => ({
  currentUser: null as { role: string; effective_role?: string } | null,
  demoMode: false,
}));

vi.mock("@/stores/authStore", () => ({
  useAuthStore: (selector: (value: typeof auth) => unknown) => selector(auth),
}));
vi.mock("./AboutOverview", () => ({ AboutOverview: () => null }));
vi.mock("./AboutAvailableRelease", () => ({ AboutAvailableRelease: () => null }));
vi.mock("./OpenSourceCredits", () => ({ OpenSourceCredits: () => null }));

function render() {
  return renderToStaticMarkup(
    <QueryClientProvider client={new QueryClient()}>
      <AboutTab />
    </QueryClientProvider>,
  );
}

describe("platform configuration export", () => {
  it("only shows the control to a platform administrator outside demo", () => {
    auth.currentUser = null;
    expect(render()).not.toMatch(/(?:Export|Import) configuration/);

    auth.currentUser = { role: "member", effective_role: "admin" };
    expect(render()).not.toMatch(/(?:Export|Import) configuration/);

    auth.currentUser = { role: "admin" };
    expect(render()).toContain("Export configuration");
    expect(render()).toContain("Import configuration");

    auth.demoMode = true;
    expect(render()).not.toMatch(/(?:Export|Import) configuration/);
  });
});
