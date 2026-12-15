import type { UserView } from "@/api/types";

export const VALID_SETTINGS_TABS = [
  "profile",
  "models",
  "engine",
  "mcp",
  "skills",
  "teams",
  "users",
  "im",
  "api",
  "others",
  "lab",
  "about",
] as const;

export type SettingsTabSlug = (typeof VALID_SETTINGS_TABS)[number];

export function isValidSettingsTab(value: string | undefined): value is SettingsTabSlug {
  return Boolean(value && (VALID_SETTINGS_TABS as readonly string[]).includes(value));
}

type SettingsActor = {
  initialized: boolean;
  demoMode: boolean;
  currentUser: Pick<UserView, "role" | "effective_role"> | null | undefined;
};

/** Real signed-in platform admins only. Demo, bootstrap, and workspace roles stay out. */
export function canOpenPlatformUsers(input: SettingsActor): boolean {
  return Boolean(input.initialized && !input.demoMode && input.currentUser?.role === "admin");
}

export function allowedSettingsTabs(input: SettingsActor): SettingsTabSlug[] {
  const effectiveRole = input.currentUser?.effective_role ?? input.currentUser?.role;
  const isAdmin = !input.initialized || input.currentUser?.role === "admin";
  const isWorkspaceAdmin = isAdmin || effectiveRole === "admin";
  let tabs: SettingsTabSlug[];
  if (input.demoMode && !isAdmin) {
    tabs = ["profile", "models", "mcp", "api", "about"];
  } else if (isAdmin) {
    tabs = [
      "profile",
      "models",
      "engine",
      "mcp",
      "skills",
      "teams",
      "im",
      "api",
      "others",
      "lab",
      "about",
    ];
  } else if (isWorkspaceAdmin) {
    tabs = ["profile", "models", "mcp", "skills", "teams", "im", "api", "about"];
  } else if (effectiveRole === "member") {
    tabs = ["profile", "models", "mcp", "skills", "im", "api", "about"];
  } else {
    tabs = input.currentUser ? ["profile", "mcp", "im", "api", "about"] : ["profile", "mcp", "im", "about"];
  }
  if (!canOpenPlatformUsers(input)) return tabs;
  const next = [...tabs];
  const at = next.indexOf("teams");
  next.splice(at >= 0 ? at + 1 : next.length, 0, "users");
  return next;
}

/** Prefer Models when the actor can open it, otherwise the first visible tab. */
export function settingsLandingTab(input: SettingsActor): SettingsTabSlug {
  const tabs = allowedSettingsTabs(input);
  if (tabs.includes("models")) return "models";
  return tabs[0] ?? "profile";
}

/** Classifies a settings slug. The page redirects other slugs to the landing tab. */
export function settingsTabGate(
  tab: string | undefined,
  input: SettingsActor,
): "allow" | "forbidden" | "missing" {
  if (!tab) return "allow";
  if (!isValidSettingsTab(tab)) return "missing";
  return allowedSettingsTabs(input).includes(tab) ? "allow" : "forbidden";
}
