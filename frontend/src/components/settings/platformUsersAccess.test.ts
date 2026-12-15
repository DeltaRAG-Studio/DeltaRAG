import { describe, expect, it } from "vitest";
import { formatDocumentTitle } from "@/components/layout/PageTitleManager";
import { headerScopeFor } from "@/components/layout/shellScope";
import { translate } from "@/i18n";
import { allowedSettingsTabs, canOpenPlatformUsers, settingsLandingTab, settingsTabGate } from "./settingsAccess";
import type { TenantView } from "@/api/types";
import { canDeleteTenant, filterTenants } from "./tenantDirectory";

const admin = { role: "admin" as const };
const tenantAdmin = { role: "member" as const, effective_role: "admin" as const };

function tenant(partial: Partial<TenantView> & Pick<TenantView, "tenant_id" | "name">): TenantView {
  return {
    slug: partial.tenant_id,
    plan: "team",
    created_at: "2026-01-01T00:00:00Z",
    ...partial,
  };
}

describe("platform users access", () => {
  it("allows only a real signed-in platform admin", () => {
    expect(canOpenPlatformUsers({ initialized: true, demoMode: false, currentUser: admin })).toBe(true);
    expect(canOpenPlatformUsers({ initialized: true, demoMode: false, currentUser: tenantAdmin })).toBe(false);
    expect(canOpenPlatformUsers({ initialized: true, demoMode: false, currentUser: { role: "member" } })).toBe(false);
    expect(canOpenPlatformUsers({ initialized: true, demoMode: false, currentUser: { role: "viewer" } })).toBe(false);
    expect(canOpenPlatformUsers({ initialized: true, demoMode: false, currentUser: null })).toBe(false);
    expect(canOpenPlatformUsers({ initialized: false, demoMode: false, currentUser: null })).toBe(false);
    expect(canOpenPlatformUsers({ initialized: false, demoMode: false, currentUser: admin })).toBe(false);
    expect(canOpenPlatformUsers({ initialized: true, demoMode: true, currentUser: admin })).toBe(false);
  });

  it("hides the users tab and answers with the existing forbidden gate", () => {
    const open = { initialized: true, demoMode: false, currentUser: admin };
    const workspace = { initialized: true, demoMode: false, currentUser: tenantAdmin };
    const member = { initialized: true, demoMode: false, currentUser: { role: "member" as const } };
    const signedOut = { initialized: true, demoMode: false, currentUser: null };
    const bootstrap = { initialized: false, demoMode: false, currentUser: null };
    const demo = { initialized: true, demoMode: true, currentUser: admin };

    expect(allowedSettingsTabs(open)).toContain("users");
    expect(allowedSettingsTabs(open)).toContain("teams");
    for (const actor of [workspace, member, signedOut, bootstrap, demo]) {
      expect(allowedSettingsTabs(actor)).not.toContain("users");
      expect(settingsTabGate("users", actor)).toBe("forbidden");
    }
    expect(settingsTabGate("users", open)).toBe("allow");
    expect(settingsTabGate("teams", workspace)).toBe("allow");
    expect(settingsTabGate("nope", open)).toBe("missing");
    expect(allowedSettingsTabs(bootstrap)).toContain("models");
    expect(allowedSettingsTabs(demo)).toContain("teams");
    const demoViewer = { initialized: true, demoMode: true, currentUser: { role: "viewer" as const } };
    const viewer = { initialized: true, demoMode: false, currentUser: { role: "viewer" as const } };
    expect(allowedSettingsTabs(demoViewer)).not.toContain("teams");
    expect(allowedSettingsTabs(demoViewer)).toContain("models");
    expect(allowedSettingsTabs(viewer)).not.toContain("models");
    expect(settingsLandingTab(demoViewer)).toBe("models");
    expect(settingsLandingTab(viewer)).toBe("profile");
    expect(settingsLandingTab(member)).toBe("models");
    expect(translate("zh", "demo.chatModelReset", { hours: 6 })).toContain("6");
    expect(translate("en", "demo.chatModelReset", { hours: 6 })).toContain("6");
  });

  it("names the global scope without borrowing a tenant", () => {
    expect(translate("zh", "shell.allDeltaRag")).toBe("所有DeltaRAG");
    expect(translate("en", "shell.allDeltaRag")).toBe("All DeltaRAG");
    for (const locale of ["zh-TW", "de", "fr", "es", "ja"] as const) {
      expect(translate(locale, "shell.allDeltaRag").length).toBeGreaterThan(0);
      expect(translate(locale, "settings.tabUsers").length).toBeGreaterThan(0);
    }
    expect(headerScopeFor("/settings/users", "admin")).toBe("global");
    expect(headerScopeFor("/settings/users", "member")).toBe("global");
    expect(headerScopeFor("/settings/teams", "admin")).toBe("workspace");
    expect(headerScopeFor("/settings/api", "member")).toBe("workspace");
    expect(headerScopeFor("/settings/profile", "admin")).toBe("personal");
    expect(headerScopeFor("/settings/models", "admin")).toBe("platform");
    expect(headerScopeFor("/settings", "admin")).toBe("platform");
    expect(headerScopeFor("/settings", "member")).toBe("personal");
    expect(headerScopeFor("/kb", "admin")).toBe("workspace");
    expect(formatDocumentTitle("/settings/users", (key) => translate("zh", key))).toBe("用户 · DeltaRAG Studio");
    expect(formatDocumentTitle("/settings/teams", (key) => translate("en", key))).toContain("Team & RBAC");
  });

  it("filters tenants and protects the default workspace", () => {
    const rows = [
      tenant({ tenant_id: "default", name: "Acme Core", slug: "default", plan: "personal" }),
      tenant({ tenant_id: "lab", name: "Research Lab", slug: "research-lab", plan: "enterprise" }),
    ];
    expect(filterTenants(rows, "enterprise").map((item) => item.tenant_id)).toEqual(["lab"]);
    expect(filterTenants(rows, "acme").map((item) => item.tenant_id)).toEqual(["default"]);
    expect(canDeleteTenant(rows[0], rows)).toBe(false);
    expect(canDeleteTenant(rows[1], rows)).toBe(true);
    expect(canDeleteTenant(rows[1], [rows[1]])).toBe(false);
  });
});
