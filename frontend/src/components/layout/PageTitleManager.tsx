import { useEffect } from "react";
import { useLocation } from "react-router-dom";
import { useI18n, type MessageKey } from "@/i18n";

const ROUTE_TITLES: Array<[RegExp, MessageKey]> = [
  [/^\/overview/, "nav.overview"],
  [/^\/kb$/, "nav.kb"],
  [/^\/chat$/, "nav.chat"],
  [/^\/people$/, "nav.people"],
  [/^\/documents$/, "nav.documents"],
  [/^\/playground$/, "nav.playground"],
  [/^\/tree(\/|$)/, "nav.tree"],
  [/^\/usage(\/|$)/, "nav.usage"],
  [/^\/benchmark(\/|$)/, "nav.benchmark"],
  [/^\/diff(\/|$)/, "title.diff"],
  [/^\/editor(\/|$)/, "title.editor"],
  [/^\/share(\/|$)/, "title.share"],
  [/^\/legal\/terms$/, "title.legalTerms"],
  [/^\/legal\/privacy$/, "title.legalPrivacy"],
  [/^\/401$/, "error.title401"],
  [/^\/403$/, "error.title403"],
  [/^\/404$/, "error.title404"],
  [/^\/500$/, "error.title500"],
  [/^\/(login)?$/, "title.login"],
];

const SETTINGS_TABS: Record<string, MessageKey> = {
  profile: "settings.tabProfile",
  models: "settings.tabModels",
  engine: "settings.tabEngine",
  mcp: "settings.tabMcp",
  skills: "settings.tabSkills",
  teams: "settings.tabRbac",
  users: "settings.tabUsers",
  im: "settings.tabIm",
  others: "settings.tabOthers",
  api: "settings.tabApi",
  lab: "settings.tabLab",
  about: "settings.tabAbout",
};

export function formatDocumentTitle(
  pathname: string,
  t: (key: MessageKey) => string,
): string {
  const key = resolveTitleKey(pathname);
  return key ? `${t(key)} · DeltaRAG Studio` : "DeltaRAG Studio";
}

function resolveTitleKey(pathname: string): MessageKey | null {
  const settings = pathname.match(/^\/settings\/([^/]+)/);
  if (settings) return SETTINGS_TABS[settings[1]] ?? "nav.settings";
  if (pathname === "/settings") return "nav.settings";
  for (const [pattern, key] of ROUTE_TITLES) {
    if (pattern.test(pathname)) return key;
  }
  return null;
}

/**
 * Keeps document.title aligned with the active language and route, so tabs,
 * history entries, and shared links all read correctly.
 */
export function PageTitleManager() {
  const { pathname } = useLocation();
  const { t } = useI18n();

  useEffect(() => {
    document.title = formatDocumentTitle(pathname, t);
  }, [pathname, t]);

  return null;
}
