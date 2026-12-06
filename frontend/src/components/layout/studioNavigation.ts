import {
  Activity, FileDiff, FlaskConical, Gauge, GitBranch, Library,
  MessageSquare, Search, Settings2, Users, type LucideIcon,
} from "lucide-react";
import type { MessageKey } from "@/i18n";

interface StudioNavItem {
  to: string;
  key: MessageKey;
  shortKey: MessageKey;
  tourId: string;
  tourTitle: MessageKey;
  tourDescription: MessageKey;
  icon: LucideIcon;
  exact: boolean;
}

export const STUDIO_NAV_ITEMS: readonly StudioNavItem[] = [
  {
    to: "/overview", key: "nav.overview", shortKey: "nav.overviewShort",
    tourId: "nav-overview", tourTitle: "tour.stepOverviewTitle", tourDescription: "tour.stepOverviewDesc",
    icon: Activity, exact: true,
  },
  {
    to: "/people", key: "nav.people", shortKey: "nav.peopleShort",
    tourId: "nav-people", tourTitle: "tour.stepPeopleTitle", tourDescription: "tour.stepPeopleDesc",
    icon: Users, exact: true,
  },
  {
    to: "/documents", key: "nav.documents", shortKey: "nav.documentsShort",
    tourId: "nav-documents", tourTitle: "tour.stepDocsTitle", tourDescription: "tour.stepDocsDesc",
    icon: FileDiff, exact: false,
  },
  {
    to: "/usage", key: "nav.usage", shortKey: "nav.usageShort",
    tourId: "nav-usage", tourTitle: "tour.stepUsageTitle", tourDescription: "tour.stepUsageDesc",
    icon: Gauge, exact: false,
  },
  {
    to: "/settings", key: "nav.settings", shortKey: "nav.settingsShort",
    tourId: "nav-settings", tourTitle: "tour.stepSettingsTitle", tourDescription: "tour.stepSettingsDesc",
    icon: Settings2, exact: false,
  },
  {
    to: "/kb", key: "nav.kb", shortKey: "nav.kbShort",
    tourId: "nav-kb", tourTitle: "tour.stepKbTitle", tourDescription: "tour.stepKbDesc",
    icon: Library, exact: true,
  },
  {
    to: "/tree", key: "nav.tree", shortKey: "nav.treeShort",
    tourId: "nav-tree", tourTitle: "tour.stepTreeTitle", tourDescription: "tour.stepTreeDesc",
    icon: GitBranch, exact: false,
  },
  {
    to: "/playground", key: "nav.playground", shortKey: "nav.playgroundShort",
    tourId: "nav-playground", tourTitle: "tour.stepPlaygroundTitle", tourDescription: "tour.stepPlaygroundDesc",
    icon: Search, exact: false,
  },
  {
    to: "/benchmark", key: "nav.benchmark", shortKey: "nav.benchmarkShort",
    tourId: "nav-benchmark", tourTitle: "tour.stepBenchmarkTitle", tourDescription: "tour.stepBenchmarkDesc",
    icon: FlaskConical, exact: true,
  },
  {
    to: "/chat", key: "nav.chat", shortKey: "nav.chatShort",
    tourId: "nav-chat", tourTitle: "tour.stepChatTitle", tourDescription: "tour.stepChatDesc",
    icon: MessageSquare, exact: false,
  },
];
