import { Building2, Globe, User } from "lucide-react";
import { useState } from "react";
import { SkillsTab } from "@/components/settings/SkillsTab";
import { ConfirmDialog } from "@/components/ui/primitives";
import { useI18n } from "@/i18n";
import { cn } from "@/lib/utils";
import { useAuthStore } from "@/stores/authStore";

export function ScopedSkillsTab({ adminToken }: { adminToken?: string }) {
  const { t, locale } = useI18n();
  const zh = locale === "zh";
  const { activeTenant, currentUser } = useAuthStore();
  const [selected, setSelected] = useState("");
  const [pendingScope, setPendingScope] = useState("");
  const [dirty, setDirty] = useState(false);

  const role = currentUser?.effective_role ?? currentUser?.role;
  const platformAdmin = currentUser?.role === "admin";
  const options = [
    ...(platformAdmin ? [{ value: "/api/v1/platform/settings/skills", label: t("skills.scopePlatform"), icon: Globe }] : []),
    ...(role === "admin" && activeTenant ? [{
      value: `/api/v1/workspaces/${encodeURIComponent(activeTenant.tenant_id)}/settings/skills`,
      label: t("skills.scopeWorkspace", { name: activeTenant.name }),
      icon: Building2,
    }] : []),
    ...(role === "member" || role === "admin" ? [{
      value: "/api/v1/me/settings/skills",
      label: t("skills.scopePersonal"),
      icon: User,
    }] : []),
  ];
  const path = options.find((item) => item.value === selected)?.value ?? options[0]?.value ?? "/api/v1/skills";
  const activeIndex = Math.max(0, options.findIndex((item) => item.value === path));
  const actorKey = JSON.stringify([activeTenant?.tenant_id, currentUser?.user_id]);

  const selectScope = (next: string) => {
    if (next === path) return;
    if (dirty) setPendingScope(next);
    else setSelected(next);
  };

  return (
    <div className="space-y-5">
      {options.length > 1 && (
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-hairline pb-4">
          <div className="min-w-0">
            <span className="block text-xs font-medium text-fg">{t("skills.scopeLabel")}</span>
            <span className="mt-0.5 block text-[11px] text-fg-muted">
              {zh
                ? "不同作用域的 Skills 会自动合并，优先级：个人 > 工作区 > 平台。"
                : "Skills merge across scopes. Precedence: Personal > Workspace > Platform."}
            </span>
          </div>
          <div
            role="tablist"
            aria-label={t("skills.scopeLabel")}
            className="relative inline-grid rounded-lg border border-hairline bg-sidebar p-0.5"
            style={{ gridTemplateColumns: `repeat(${options.length}, minmax(0, 1fr))` }}
          >
            <span
              aria-hidden="true"
              className="pointer-events-none absolute bottom-0.5 left-0.5 top-0.5 rounded-[6px] bg-card shadow-2xs transition-transform duration-200 ease-[cubic-bezier(0.22,1,0.36,1)]"
              style={{
                width: `calc((100% - 4px) / ${options.length})`,
                transform: `translateX(${activeIndex * 100}%)`,
              }}
            />
            {options.map((option) => {
              const active = option.value === path;
              const Icon = option.icon;
              return (
                <button
                  key={option.value}
                  type="button"
                  role="tab"
                  aria-selected={active}
                  onClick={() => selectScope(option.value)}
                  className={cn(
                    "relative z-10 inline-flex cursor-pointer items-center justify-center gap-1.5 whitespace-nowrap rounded-[6px] px-2.5 py-1 text-xs font-medium transition-colors",
                    active ? "text-fg" : "text-fg-muted hover:text-fg",
                  )}
                >
                  <Icon className="h-3.5 w-3.5 shrink-0" />
                  <span className="max-w-[120px] truncate">{option.label}</span>
                </button>
              );
            })}
          </div>
        </div>
      )}

      <SkillsTab
        key={JSON.stringify([path, actorKey])}
        path={path}
        actorKey={actorKey}
        canManage={options.length > 0}
        adminToken={adminToken}
        onDraftChange={setDirty}
      />

      <ConfirmDialog
        open={Boolean(pendingScope)}
        onOpenChange={(open) => !open && setPendingScope("")}
        title={t("settings.unsavedHint")}
        description={t("skills.switchScopeDiscard")}
        confirmLabel={t("editor.discardDraft")}
        cancelLabel={t("shell.cancel")}
        onConfirm={() => {
          setSelected(pendingScope);
          setPendingScope("");
          setDirty(false);
        }}
      />
    </div>
  );
}
