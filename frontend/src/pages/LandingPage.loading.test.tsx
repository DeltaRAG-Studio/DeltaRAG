import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { routeSkeletonKind } from "@/components/layout/RouteFallback";
import { LoginSkeleton } from "@/components/ui/LoginSkeleton";
import { LandingPage } from "@/pages/LandingPage";
import { useAuthStore } from "@/stores/authStore";

vi.mock("@/stores/authStore", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/stores/authStore")>();
  // Render each server-side test with the selected auth snapshot.
  const store = actual.useAuthStore;
  type AuthState = ReturnType<typeof store.getState>;
  const useSnapshot = (select?: (state: AuthState) => unknown) => {
    const snapshot = store.getState();
    return select ? select(snapshot) : snapshot;
  };
  return { ...actual, useAuthStore: Object.assign(useSnapshot, store) };
});

const initialAuth = useAuthStore.getState();

function renderLogin(path = "/login") {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return renderToStaticMarkup(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <LandingPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("login first screen", () => {
  afterEach(() => {
    useAuthStore.setState(initialAuth, true);
  });

  it("uses the sign-in skeleton for lazy / and /login routes only", () => {
    expect(routeSkeletonKind("/login")).toBe("login");
    expect(routeSkeletonKind("/")).toBe("login");
    expect(routeSkeletonKind("/legal/terms")).toBe("page");
    expect(routeSkeletonKind("/overview")).toBe("workspace");
  });

  it("matches the shared skeleton treatment while auth is still initializing", () => {
    useAuthStore.setState({ loaded: false, currentUser: null });
    const html = renderLogin();
    expect(html).toContain('data-testid="login-skeleton"');
    expect(html).toContain("skeleton-shimmer");
    expect(html).not.toContain("<form");
    expect(html).not.toContain("Sign in to DeltaRAG");
    expect(html).not.toContain("Initialize platform admin");
  });

  it("shows the login form once auth status is ready, including an error query", () => {
    useAuthStore.setState({
      loaded: true,
      initialized: true,
      demoMode: false,
      currentUser: null,
      allowOpenSignup: true,
    });
    const html = renderLogin("/login?oauth_error=access_denied");
    expect(html).not.toContain('data-testid="login-skeleton"');
    expect(html).toContain("Sign in to DeltaRAG");
    expect(html).toContain('type="email"');
    expect(html).toContain("Sign in");
  });

  it("shows registration when the workspace still needs its first admin", () => {
    useAuthStore.setState({
      loaded: true,
      initialized: false,
      demoMode: false,
      currentUser: null,
      allowOpenSignup: false,
    });
    const html = renderLogin();
    expect(html).not.toContain('data-testid="login-skeleton"');
    expect(html).toContain("Initialize platform admin");
    expect(html).toContain("Username");
    expect(html).not.toContain("Sign in to DeltaRAG");
  });

  it("defaults to the prism layout and can render the classic layout", () => {
    useAuthStore.setState({ loaded: true, initialized: true, currentUser: null });
    expect(renderLogin()).toContain("dark:bg-[#07080d]");
    useAuthStore.setState({ loginPrismStage: false });
    expect(renderLogin()).not.toContain("dark:bg-[#07080d]");
  });

  it("defaults to the demo tab and keeps production login and registration visible before setup", () => {
    useAuthStore.setState({
      loaded: true,
      initialized: false,
      demoMode: false,
      demoInfo: {
        enabled: true,
        workspace_name: "DeltaRAG Live Demo",
        reset_interval_hours: 6,
        readonly: true,
        max_chat_turns: 30,
        max_chat_message_chars: 2000,
        allowed_benchmark_datasets: ["deltarag_core"],
      },
    });
    const html = renderLogin();
    expect(html.match(/role="tab"/g)).toHaveLength(3);
    expect(html).toMatch(/role="tab" aria-selected="true"[^>]*>Demo<\/button>/);
    expect(html).toContain(">Sign in</button>");
    expect(html).toContain(">Sign up</button>");
    expect(html).toContain("Enter Live Demo");
    expect(renderLogin("/login?oauth_error=access_denied")).toContain('type="email"');
  });
});

describe("LoginSkeleton", () => {
  it("is a busy status placeholder built from the shimmer skeleton", () => {
    const html = renderToStaticMarkup(<LoginSkeleton />);
    expect(html).toContain('role="status"');
    expect(html).toContain('aria-busy="true"');
    expect(html).toContain("skeleton-shimmer");
    expect(html).not.toContain("<input");
  });
});
