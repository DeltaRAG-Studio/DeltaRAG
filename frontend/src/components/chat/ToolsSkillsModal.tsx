import { Check, Globe, Search, Sparkles, Wrench } from "lucide-react";
import { useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import type { ChatMetaResponse } from "@/api/types";
import {
  Badge,
  Button,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  Input,
} from "@/components/ui/primitives";
import { useI18n } from "@/i18n";
import { cn } from "@/lib/utils";

interface ToolsSkillsModalProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  chatMeta?: ChatMetaResponse;
  webSearchConfigured: boolean;
  enabledTools: string[];
  enabledSkills: string[];
  onToggleTool: (name: string) => void;
  onToggleSkill: (id: string) => void;
}

export function ToolsSkillsModal({
  open,
  onOpenChange,
  chatMeta,
  webSearchConfigured,
  enabledTools,
  enabledSkills,
  onToggleTool,
  onToggleSkill,
}: ToolsSkillsModalProps) {
  const navigate = useNavigate();
  const { locale, t } = useI18n();
  const [search, setSearch] = useState("");
  const [category, setCategory] = useState<
    "all" | "builtin_mcp" | "web_search" | "external_mcp" | "skills"
  >("all");

  const { filteredTools, filteredSkills } = useMemo(() => {
    const q = search.trim().toLowerCase();
    const tools = (chatMeta?.tools ?? []).filter((tool) => {
      const src = tool.source ?? "builtin_mcp";
      if (category === "skills") return false;
      if (category !== "all" && src !== category) return false;
      if (!q) return true;
      return (
        tool.name.toLowerCase().includes(q) ||
        tool.description.toLowerCase().includes(q) ||
        (tool.server_name ?? "").toLowerCase().includes(q)
      );
    });
    const skills = (chatMeta?.skills ?? []).filter((skill) => {
      if (category !== "all" && category !== "skills") return false;
      if (!q) return true;
      return (
        skill.name_zh.toLowerCase().includes(q) ||
        skill.name_en.toLowerCase().includes(q) ||
        skill.desc_zh.toLowerCase().includes(q) ||
        skill.desc_en.toLowerCase().includes(q)
      );
    });
    return { filteredTools: tools, filteredSkills: skills };
  }, [chatMeta, search, category]);

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-xl rounded-2xl">
        <DialogHeader>
          <DialogTitle>{t("chat.toolsModalTitle")}</DialogTitle>
          <DialogDescription>{t("chat.toolsModalDesc")}</DialogDescription>
        </DialogHeader>

        <div className="space-y-3">
          <div className="relative">
            <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-fg-muted" />
            <Input
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder={t("chat.filterToolsPlaceholder")}
              className="pl-8"
            />
          </div>

          <div className="flex items-center gap-1.5 overflow-x-auto no-scrollbar pb-0.5 sm:flex-wrap sm:overflow-visible">
            {(
              [
                { id: "all", label: t("chat.catAll") },
                { id: "builtin_mcp", label: t("chat.catBuiltin") },
                { id: "web_search", label: t("chat.catWeb") },
                { id: "external_mcp", label: t("chat.catExternal") },
                { id: "skills", label: t("chat.catSkills") },
              ] as const
            ).map((cat) => (
              <button
                key={cat.id}
                type="button"
                onClick={() => setCategory(cat.id)}
                className={cn(
                  "shrink-0 whitespace-nowrap rounded-full border px-2.5 py-1 text-[11px] font-medium transition-colors cursor-pointer",
                  category === cat.id
                    ? "border-accent bg-accent text-accent-fg"
                    : "border-hairline bg-sidebar/50 text-fg-secondary hover:bg-muted hover:text-fg",
                )}
              >
                {cat.label}
              </button>
            ))}
          </div>

          {filteredTools.length === 0 && filteredSkills.length === 0 ? (
            <div className="rounded-xl border border-dashed border-hairline py-8 text-center text-xs text-fg-muted">
              {t("chat.noToolsMatch")}
            </div>
          ) : (
            <div className="max-h-[360px] space-y-2 overflow-y-auto pr-1">
              {filteredTools.map((tool) => {
                const isWeb = tool.source === "web_search";
                const unconfiguredWeb = tool.configured === false || (tool.configured === undefined && isWeb && !webSearchConfigured);
                const on = !unconfiguredWeb && enabledTools.includes(tool.name);
                return (
                  <div
                    key={tool.name}
                    onClick={() => {
                      if (!unconfiguredWeb) onToggleTool(tool.name);
                    }}
                    className={cn(
                      "flex flex-wrap sm:flex-nowrap items-start justify-between gap-2.5 sm:gap-3 rounded-xl border p-3 transition-colors",
                      unconfiguredWeb
                        ? "border-hairline bg-sidebar/30"
                        : on
                          ? "border-hairline-strong bg-sidebar/60 cursor-pointer"
                          : "border-hairline bg-card hover:bg-muted/40 cursor-pointer",
                    )}
                  >
                    <div className="min-w-0 flex-1 space-y-1">
                      <div className="flex flex-wrap items-center gap-1.5">
                        {isWeb ? (
                          <Globe className="h-3.5 w-3.5 text-delta-shifted" />
                        ) : (
                          <Wrench className="h-3.5 w-3.5 text-fg-muted" />
                        )}
                        <span className="font-mono text-xs font-medium text-fg">
                          {tool.name}
                        </span>
                        <Badge className="text-[10px]">
                          {isWeb
                            ? t("chat.catWeb")
                            : tool.source === "external_mcp"
                              ? tool.server_name || t("chat.catExternal")
                              : t("chat.catBuiltin")}
                        </Badge>
                      </div>
                      <p className="text-[11.5px] leading-relaxed text-fg-muted">
                        {tool.description}
                      </p>
                    </div>
                    {unconfiguredWeb ? (
                      <Button
                        type="button"
                        variant="secondary"
                        size="sm"
                        onClick={(e) => {
                          e.stopPropagation();
                          onOpenChange(false);
                          navigate("/settings/models");
                        }}
                      >
                        {t("chat.configureInSettings")}
                      </Button>
                    ) : (
                      <span
                        className={cn(
                          "mt-0.5 flex h-4 w-4 shrink-0 items-center justify-center rounded border transition-colors",
                          on
                            ? "border-accent bg-accent text-accent-fg"
                            : "border-hairline-strong",
                        )}
                      >
                        {on && <Check className="h-3 w-3" />}
                      </span>
                    )}
                  </div>
                );
              })}

              {filteredSkills.map((skill) => {
                const on = enabledSkills.includes(skill.id);
                return (
                  <div
                    key={skill.id}
                    onClick={() => onToggleSkill(skill.id)}
                    className={cn(
                      "flex items-start justify-between gap-3 rounded-xl border p-3 transition-colors cursor-pointer",
                      on
                        ? "border-hairline-strong bg-sidebar/60"
                        : "border-hairline bg-card hover:bg-muted/40",
                    )}
                  >
                    <div className="min-w-0 flex-1 space-y-1">
                      <div className="flex items-center gap-1.5">
                        <Sparkles className="h-3.5 w-3.5 text-delta-inserted" />
                        <span className="text-xs font-medium text-fg">
                          {locale === "zh" ? skill.name_zh : skill.name_en}
                        </span>
                        <Badge className="text-[10px]">{t("chat.catSkills")}</Badge>
                      </div>
                      <p className="text-[11.5px] leading-relaxed text-fg-muted">
                        {locale === "zh" ? skill.desc_zh : skill.desc_en}
                      </p>
                    </div>
                    <span
                      className={cn(
                        "mt-0.5 flex h-4 w-4 shrink-0 items-center justify-center rounded border transition-colors",
                        on
                          ? "border-accent bg-accent text-accent-fg"
                          : "border-hairline-strong",
                      )}
                    >
                      {on && <Check className="h-3 w-3" />}
                    </span>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
}
