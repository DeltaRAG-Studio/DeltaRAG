import { GitHubSkillsImport } from "./GitHubSkillsImport";
import { Switch } from "@/components/ui/Switch";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ChevronDown, FileCode2, Loader2, Plus, Trash2, Upload } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { toast } from "sonner";
import { api } from "@/api/client";
import type { CustomSkillView } from "@/api/types";
import { DialogMarkdown } from "@/components/ui/DialogMarkdown";
import {
  Badge,
  Button,
  Collapsible,
  ConfirmDialog,
  Input,
  Textarea,
} from "@/components/ui/primitives";
import { useI18n } from "@/i18n";
import { cn } from "@/lib/utils";

export function SkillsTab({
  adminToken,
  canManage, path, actorKey, onDraftChange,
}: {
  adminToken?: string;
  canManage: boolean;
  path: string;
  actorKey: string;
  onDraftChange: (dirty: boolean) => void;
}) {
  const queryClient = useQueryClient();
  const { locale, t } = useI18n();

  const [addSkillOpen, setAddSkillOpen] = useState(false);
  const [skillName, setSkillName] = useState("");
  const [skillDesc, setSkillDesc] = useState("");
  const [skillPrompt, setSkillPrompt] = useState("");
  const [expandedSkillIds, setExpandedSkillIds] = useState<Record<string, boolean>>({});
  const [deleteTarget, setDeleteTarget] = useState<CustomSkillView | null>(null);
  const skillFileRef = useRef<HTMLInputElement>(null);

  const hasDraft = Boolean(skillName || skillDesc || skillPrompt);
  useEffect(() => onDraftChange(hasDraft), [hasDraft, onDraftChange]);

  const { data: skillsData, error } = useQuery({
    queryKey: ["skills-list", path, actorKey, adminToken ?? ""],
    queryFn: () => api.listSkills(path, adminToken),
    retry: false,
  });

  const createSkillMutation = useMutation({
    mutationFn: () =>
      api.createSkill(
        path, {
          name: skillName.trim(),
          description: skillDesc.trim(),
          prompt: skillPrompt.trim(),
          enabled: true,
        },
        adminToken,
      ),
    onSuccess: (created) => {
      setSkillName("");
      setSkillDesc("");
      setSkillPrompt("");
      setAddSkillOpen(false);
      queryClient.invalidateQueries({ queryKey: ["skills-list"] });
      queryClient.invalidateQueries({ queryKey: ["chat-meta"] });
      toast.success(t("skills.addedToast", { name: created.name }));
    },
    onError: (err: Error) => toast.error(err.message),
  });

  const uploadSkillMutation = useMutation({
    mutationFn: (file: File) => api.uploadSkill(path, file, adminToken),
    onSuccess: (created) => {
      queryClient.invalidateQueries({ queryKey: ["skills-list"] });
      queryClient.invalidateQueries({ queryKey: ["chat-meta"] });
      toast.success(t("skills.uploadedToast", { name: created.name }));
    },
    onError: (err: Error) => toast.error(err.message),
  });

  const toggleSkillMutation = useMutation({
    mutationFn: ({ skill, enabled }: { skill: CustomSkillView; enabled: boolean }) =>
      api.toggleSkill(path, skill, enabled, adminToken),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["chat-meta"] });
      return queryClient.invalidateQueries({ queryKey: ["skills-list"] });
    },
    onError: (err: Error) => toast.error(err.message),
  });

  const deleteSkillMutation = useMutation({
    mutationFn: (skill: CustomSkillView) => api.deleteSkill(path, skill, adminToken),
    onSuccess: () => {
      setDeleteTarget(null);
      queryClient.invalidateQueries({ queryKey: ["skills-list"] });
      queryClient.invalidateQueries({ queryKey: ["chat-meta"] });
      toast.success(t("skills.deletedToast"));
    },
    onError: (err: Error) => toast.error(err.message),
  });

  if (error) return <p role="alert" className="text-sm text-delta-danger">{error.message}</p>;

  return (
    <div className="flex flex-col gap-6 divide-y divide-hairline">
      {/* Custom Skills */}
      <section className="space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="text-sm font-semibold text-fg">{t("skills.customTitle")}</h2>
            <p className="mt-0.5 text-xs text-fg-muted">{t("skills.customSub")}</p>
          </div>
          {canManage && (
          <div className="flex flex-wrap items-center gap-2">
            <GitHubSkillsImport path={path} adminToken={adminToken} />
            <input
              ref={skillFileRef}
              type="file"
              accept=".md,.markdown,.txt,.json"
              className="hidden"
              onChange={(e) => {
                const f = e.target.files?.[0];
                if (f) uploadSkillMutation.mutate(f);
                e.target.value = "";
              }}
            />
            <Button
              variant="secondary"
              size="sm"
              disabled={uploadSkillMutation.isPending}
              onClick={() => skillFileRef.current?.click()}
            >
              {uploadSkillMutation.isPending ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Upload className="h-3.5 w-3.5" />
              )}
              {t("skills.uploadBtn")}
            </Button>
            <Button
              variant={addSkillOpen ? "ghost" : "primary"}
              size="sm"
              onClick={() => setAddSkillOpen((v) => !v)}
            >
              <Plus
                className={cn(
                  "h-3.5 w-3.5 transition-transform duration-200",
                  addSkillOpen && "rotate-45",
                )}
              />
              {addSkillOpen ? t("shell.cancel") : t("skills.createBtn")}
            </Button>
          </div>
          )}
        </div>

        <Collapsible open={addSkillOpen}>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              if (!skillName.trim() || !skillPrompt.trim()) return;
              createSkillMutation.mutate();
            }}
            className="rounded-xl border border-hairline bg-sidebar/40 p-4 space-y-3 mb-2"
          >
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div className="space-y-1.5">
                <label className="text-[11px] font-medium text-fg-secondary">
                  {t("skills.nameLabel")}
                </label>
                <Input
                  required
                  value={skillName}
                  onChange={(e) => setSkillName(e.target.value)}
                  placeholder={t("skills.namePlaceholder")}
                />
              </div>
              <div className="space-y-1.5">
                <label className="text-[11px] font-medium text-fg-secondary">
                  {t("skills.descLabel")}
                </label>
                <Input
                  value={skillDesc}
                  onChange={(e) => setSkillDesc(e.target.value)}
                  placeholder={t("skills.descPlaceholder")}
                />
              </div>
            </div>
            <div className="space-y-1.5">
              <label className="text-[11px] font-medium text-fg-secondary">
                {t("skills.promptLabel")}
              </label>
              <Textarea
                required
                rows={4}
                value={skillPrompt}
                onChange={(e) => setSkillPrompt(e.target.value)}
                placeholder={t("skills.promptPlaceholder")}
                className="font-mono text-xs"
              />
            </div>
            <div className="flex justify-end gap-2">
              <Button
                type="button"
                variant="ghost"
                size="sm"
                onClick={() => setAddSkillOpen(false)}
              >
                {t("shell.cancel")}
              </Button>
              <Button
                type="submit"
                variant="primary"
                size="sm"
                disabled={createSkillMutation.isPending}
              >
                {createSkillMutation.isPending && (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                )}
                {t("skills.saveBtn")}
              </Button>
            </div>
          </form>
        </Collapsible>

        {(skillsData?.custom ?? []).length === 0 ? (
          <div className="rounded-xl border border-dashed border-hairline px-4 py-6 text-center text-xs text-fg-muted">
            {t("skills.customEmpty")}
          </div>
        ) : (
          <div className="space-y-2">
            {(skillsData?.custom ?? []).map((sk) => {
              const open = Boolean(expandedSkillIds[sk.id]);
              return (
                <div
                  key={sk.id}
                  className="rounded-xl border border-hairline bg-sidebar/25 overflow-hidden"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2 px-3.5 py-2.5">
                    <button
                      type="button"
                      onClick={() =>
                        setExpandedSkillIds((prev) => ({ ...prev, [sk.id]: !prev[sk.id] }))
                      }
                      className="flex items-center gap-2.5 text-left min-w-0 flex-1 cursor-pointer"
                    >
                      <FileCode2 className="h-4 w-4 shrink-0 text-fg-muted" />
                      <div className="min-w-0">
                        <div className="flex flex-wrap items-center gap-1.5 sm:gap-2">
                          <span className="text-[13px] font-medium text-fg truncate">
                            {sk.name}
                          </span>
                          {sk.source_filename && (
                            <Badge className="font-mono text-[10px]">
                              {sk.source_filename}
                            </Badge>
                          )}
                        </div>
                        {sk.description && (
                          <div className="truncate text-[11.5px] text-fg-muted">
                            {sk.description}
                          </div>
                        )}
                      </div>
                    </button>

                    <div className="flex items-center gap-1.5">
                      {canManage && (
                        <label className="inline-flex items-center gap-1.5 px-2 text-xs text-fg-secondary cursor-pointer select-none">
                          <Switch
                            aria-label={sk.name} disabled={toggleSkillMutation.isPending}
                            checked={sk.enabled}
                            onChange={(e) =>
                              toggleSkillMutation.mutate({
                                skill: sk,
                                enabled: e.target.checked,
                              })
                            }
                          />
                          <span>{sk.enabled ? t("common.enabled") : t("common.disabled")}</span>
                        </label>
                      )}

                      <button
                        type="button"
                        aria-label="Toggle skill prompt"
                        onClick={() =>
                          setExpandedSkillIds((prev) => ({ ...prev, [sk.id]: !prev[sk.id] }))
                        }
                        className="rounded-md p-1.5 text-fg-muted hover:bg-muted hover:text-fg transition-colors cursor-pointer"
                      >
                        <ChevronDown
                          className={cn(
                            "h-3.5 w-3.5 transition-transform duration-200",
                            !open && "-rotate-90",
                          )}
                        />
                      </button>

                      {canManage && (
                        <button
                          type="button"
                          aria-label={`Delete ${sk.name}`}
                          onClick={() => setDeleteTarget(sk)}
                          className="rounded-md p-1.5 text-fg-muted hover:bg-muted hover:text-delta-danger transition-colors cursor-pointer"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      )}
                    </div>
                  </div>

                  <Collapsible open={open}>
                    <div className="max-h-56 overflow-y-auto border-t border-hairline bg-canvas/70 px-3.5 py-2.5 text-[12.5px] leading-relaxed text-fg-secondary">
                      <DialogMarkdown text={sk.prompt} always />
                    </div>
                  </Collapsible>
                </div>
              );
            })}
          </div>
        )}
      </section>

      {/* Built-in Skills */}
      <section className="pt-6 space-y-3">
        <div>
          <h2 className="text-sm font-semibold text-fg">{t("skills.builtinTitle")}</h2>
          <p className="mt-0.5 text-xs text-fg-muted">{t("skills.builtinSub")}</p>
        </div>
        <div className="space-y-2">
          {(skillsData?.builtin ?? []).map((sk) => {
            const open = Boolean(expandedSkillIds[sk.id]);
            return (
              <div
                key={sk.id}
                className="rounded-xl border border-hairline bg-sidebar/20 overflow-hidden"
              >
                <button
                  type="button"
                  onClick={() =>
                    setExpandedSkillIds((prev) => ({ ...prev, [sk.id]: !prev[sk.id] }))
                  }
                  className="flex w-full items-center justify-between gap-2 px-3.5 py-2.5 text-left hover:bg-muted/40 transition-colors cursor-pointer"
                >
                  <div className="min-w-0">
                    <div className="flex items-center gap-2">
                      <span className="text-[13px] font-medium text-fg">
                        {locale === "zh" ? sk.name_zh : sk.name_en}
                      </span>
                      <Badge className="text-[10px]">{t("skills.builtinBadge")}</Badge>
                    </div>
                    <div className="text-[11.5px] text-fg-muted mt-0.5">
                      {locale === "zh" ? sk.desc_zh : sk.desc_en}
                    </div>
                  </div>
                  <ChevronDown
                    className={cn(
                      "h-3.5 w-3.5 shrink-0 text-fg-muted transition-transform duration-200",
                      !open && "-rotate-90",
                    )}
                  />
                </button>
                <Collapsible open={open}>
                  <div className="border-t border-hairline bg-canvas/70 px-3.5 py-2.5 text-[12.5px] leading-relaxed text-fg-secondary">
                    <DialogMarkdown text={sk.prompt} always />
                  </div>
                </Collapsible>
              </div>
            );
          })}
        </div>
      </section>

      <ConfirmDialog
        open={Boolean(deleteTarget)}
        onOpenChange={(open) => {
          if (!open) setDeleteTarget(null);
        }}
        title={t("skills.confirmDeleteTitle", { name: deleteTarget?.name ?? "" })}
        description={t("skills.confirmDeleteDesc")}
        cancelLabel={t("shell.cancel")}
        confirmLabel={t("chat.confirmDeleteBtn")}
        pending={deleteSkillMutation.isPending}
        onConfirm={() => {
          if (deleteTarget) deleteSkillMutation.mutate(deleteTarget);
        }}
      />
    </div>
  );
}
