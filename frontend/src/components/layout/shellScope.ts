export type HeaderScope = "personal" | "platform" | "workspace" | "collection" | "global";

export function isPlatformUsersPath(pathname: string): boolean {
  return pathname === "/settings/users" || pathname.startsWith("/settings/users/");
}

/** Header scope for the shell. `/settings/users` is global and does not follow the active tenant. */
export function headerScopeFor(pathname: string, role: string | undefined): HeaderScope {
  if (isPlatformUsersPath(pathname)) return "global";
  const [, page, settingsTab] = pathname.split("/");
  if (page === "settings") {
    if (settingsTab === "teams" || settingsTab === "api") return "workspace";
    if (settingsTab === "profile" || settingsTab === "im" || (!settingsTab && role !== "admin")) {
      return "personal";
    }
    return "platform";
  }
  if (page === "kb" || page === "usage" || page === "people") return "workspace";
  return "collection";
}
