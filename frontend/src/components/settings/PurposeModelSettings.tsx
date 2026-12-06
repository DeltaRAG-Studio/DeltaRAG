import { Sparkles } from "lucide-react";
import type { ModelPurpose, PurposeModels } from "@/api/types";
import { AiModelIcon } from "@/components/mcp/HarnessLogos";
import { OptionSelect } from "@/components/ui/OptionSelect";
import { Switch } from "@/components/ui/Switch";
import { useI18n } from "@/i18n";

const PURPOSES = [
  { id: "title", labelKey: "settings.purposeTitle", descZh: "自动为新对话生成简短标题", descEn: "Auto-generate concise titles for new chats" },
  { id: "follow_ups", labelKey: "settings.purposeFollowUps", descZh: "回复后推荐可继续追问的问题", descEn: "Suggest follow-up questions after answers" },
  { id: "writing", labelKey: "settings.purposeWriting", descZh: "文档编辑器中的 AI 写作辅助", descEn: "AI writing assistance in the document editor" },
] as const;

export function PurposeModelSettings({ value, models, onChange }: {
  value: PurposeModels;
  models: string[];
  onChange: (next: PurposeModels) => void;
}) {
  const { t, locale } = useI18n();
  const zh = locale === "zh";
  const uniqueModels = [...new Set(models.map((m) => m.trim()).filter(Boolean))];

  return (
    <section className="space-y-3.5 pt-6">
      <div>
        <h2 className="flex items-center gap-2 text-sm font-semibold text-fg">
          <Sparkles className="h-4 w-4 text-fg-muted" />
          {t("settings.modelPurposes")}
        </h2>
        <p className="mt-0.5 text-xs text-fg-muted">
          {zh
            ? "为轻量辅助任务指定独立模型，或留空以跟随默认对话模型。"
            : "Assign a dedicated LLM for lightweight helper tasks, or inherit the default chat model."}
        </p>
      </div>

      <div className="space-y-2">
        {PURPOSES.map(({ id: purpose, labelKey, descZh, descEn }) => {
          const current = value[purpose] ?? { model: "", enabled: true };
          const update = (next: PurposeModels[ModelPurpose]) => onChange({ ...value, [purpose]: next });
          const modelOptions = [
            {
              value: "",
              label: t("settings.purposeInherit"),
              description: zh ? "使用当前默认 LLM 模型" : "Use the active default LLM",
              icon: <Sparkles className="h-3.5 w-3.5 text-fg-muted" />,
            },
            ...uniqueModels.map((model) => ({
              value: model,
              label: model,
              description: zh ? "已配置的对话模型" : "Configured chat model",
              icon: <AiModelIcon model={model} size={14} />,
            })),
            ...(current.model && !uniqueModels.includes(current.model)
              ? [{
                  value: current.model,
                  label: current.model,
                  description: zh ? "当前指定模型" : "Custom configured model",
                  icon: <AiModelIcon model={current.model} size={14} />,
                }]
              : []),
          ];

          return (
            <div
              key={purpose}
              className="grid gap-3 rounded-xl border border-hairline bg-sidebar/20 px-3.5 py-2.5 sm:grid-cols-[15rem_1fr] sm:items-center"
            >
              <label className="flex cursor-pointer select-none items-start gap-2.5">
                <Switch
                  checked={current.enabled}
                  onChange={(event) => update({ ...current, enabled: event.target.checked })}
                  className="mt-0.5"
                />
                <span className="min-w-0">
                  <span className="block text-xs font-medium text-fg">{t(labelKey)}</span>
                  <span className="block text-[10.5px] text-fg-muted">{zh ? descZh : descEn}</span>
                </span>
              </label>
              <OptionSelect
                ariaLabel={t(labelKey)}
                size="sm"
                value={current.model}
                disabled={!current.enabled}
                onValueChange={(next) => update({ ...current, model: next })}
                options={modelOptions}
              />
            </div>
          );
        })}
      </div>
    </section>
  );
}
