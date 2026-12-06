import { useEditorState, type Editor } from "@tiptap/react";
import {
  AlignLeft,
  ArrowRight,
  ArrowUp,
  Check,
  Copy,
  FilePlus2,
  Languages,
  ListTree,
  Loader2,
  Maximize2,
  Minimize2,
  Palette,
  PenLine,
  Replace,
  RotateCcw,
  Sparkles,
  X,
} from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { toast } from "sonner";
import { api } from "@/api/client";
import type { EditorAssistPayload } from "@/api/types";
import { MarkdownRenderer } from "@/components/chat/MarkdownRenderer";
import { BrandLogo } from "@/components/ui/BrandLogo";
import { OptionSelect } from "@/components/ui/OptionSelect";
import { Badge, Button } from "@/components/ui/primitives";
import { useI18n } from "@/i18n";
import { markdownToHtml } from "@/lib/editorMarkdown";
import { cn, copyToClipboard } from "@/lib/utils";

const ACTION_META = [
  { id: "improve", labelKey: "editor.aiImprove", icon: Sparkles, descZh: "优化语句流畅度与表达清晰度", descEn: "Polish clarity, grammar, and flow" },
  { id: "expand", labelKey: "editor.aiExpand", icon: Maximize2, descZh: "补充细节、背景与例证", descEn: "Add detail, context, and examples" },
  { id: "shorten", labelKey: "editor.aiShorten", icon: Minimize2, descZh: "精炼冗余内容，保留核心信息", descEn: "Condense while keeping key meaning" },
  { id: "continue", labelKey: "editor.aiContinue", icon: ArrowRight, descZh: "承接上下文自然续写后续段落", descEn: "Continue writing from current context" },
  { id: "outline", labelKey: "editor.aiOutline", icon: ListTree, descZh: "整理结构化标题与章节提纲", descEn: "Organize into structured headings" },
  { id: "summarize", labelKey: "editor.aiSummarize", icon: AlignLeft, descZh: "提炼要点并生成简洁摘要", descEn: "Distill key takeaways concisely" },
  { id: "translate", labelKey: "editor.aiTranslate", icon: Languages, descZh: "中英文互译或按指令转换语种", descEn: "Translate cleanly across languages" },
  { id: "tone", labelKey: "editor.aiTone", icon: Palette, descZh: "调整为更专业、正式或口语化语气", descEn: "Adjust style, formality, or tone" },
  { id: "custom", labelKey: "editor.aiCustom", icon: PenLine, descZh: "完全按照输入指令自由生成", descEn: "Follow your custom prompt below" },
] as const;

const STARTER_ACTIONS: EditorAssistPayload["action"][] = [
  "improve",
  "expand",
  "shorten",
  "continue",
  "outline",
  "translate",
];

interface AssistTurn {
  id: string;
  action: EditorAssistPayload["action"];
  instruction: string;
  text: string;
  doc: Editor["state"]["doc"];
  from: number;
  to: number;
  selected: boolean;
  selectionChars: number;
}

export function EditorWritingSidebar({ editor, onClose }: { editor: Editor; onClose: () => void }) {
  const { t, locale } = useI18n();
  const zh = locale === "zh";
  const [action, setAction] = useState<EditorAssistPayload["action"]>("improve");
  const [instruction, setInstruction] = useState("");
  const [pending, setPending] = useState(false);
  const [turns, setTurns] = useState<AssistTurn[]>([]);
  const [copiedId, setCopiedId] = useState<string | null>(null);
  const feedRef = useRef<HTMLDivElement | null>(null);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);

  // Live selection telemetry from Tiptap
  const selectionChars = useEditorState({
    editor,
    selector: ({ editor: current }) => {
      const { from, to, empty } = current.state.selection;
      return empty ? 0 : current.state.doc.textBetween(from, to, "\n").length;
    },
  });

  useEffect(() => {
    if (feedRef.current) {
      feedRef.current.scrollTop = feedRef.current.scrollHeight;
    }
  }, [turns.length, pending]);

  const generate = async (overrideAction?: EditorAssistPayload["action"], overrideInstruction?: string) => {
    if (pending) return;
    const activeAction = overrideAction ?? action;
    const activeInstruction = (overrideInstruction ?? instruction).trim();
    const doc = editor.state.doc;
    const { from, to, empty } = editor.state.selection;
    const selected = !empty;
    const text = selected ? doc.textBetween(from, to, "\n\n") : editor.getText();
    if ((!text.trim() && !(activeAction === "custom" && activeInstruction)) || text.length > 20000) {
      toast.error(t(text.trim() ? "editor.selectShorter" : "editor.aiNeedText"));
      return;
    }

    setPending(true);
    try {
      const result = await api.assistEditor({
        action: activeAction,
        text,
        instruction: activeInstruction,
        locale,
      });
      setTurns((prev) => [
        ...prev,
        {
          id: `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
          action: activeAction,
          instruction: activeInstruction,
          text: result.text,
          doc,
          from,
          to,
          selected,
          selectionChars: selected ? text.length : 0,
        },
      ]);
      if (overrideInstruction === undefined) setInstruction("");
    } catch (error) {
      toast.error(error instanceof Error ? error.message : String(error));
    } finally {
      setPending(false);
    }
  };

  const applyTurn = (turn: AssistTurn, replace: boolean) => {
    if (!editor.isEditable || !editor.state.doc.eq(turn.doc)) {
      toast.error(t("editor.changedWhileWriting"));
      return;
    }
    const range = replace
      ? { from: turn.from, to: turn.to }
      : turn.selected
        ? turn.to
        : editor.state.doc.content.size;
    if (editor.chain().focus().insertContentAt(range, markdownToHtml(turn.text)).run()) {
      toast.success(t("editor.aiDone"));
    }
  };

  const copyTurn = async (turn: AssistTurn) => {
    await copyToClipboard(turn.text);
    setCopiedId(turn.id);
    window.setTimeout(() => setCopiedId((prev) => (prev === turn.id ? null : prev)), 1600);
  };

  const actionLabel = (id: EditorAssistPayload["action"]) => {
    const meta = ACTION_META.find((item) => item.id === id);
    return meta ? t(meta.labelKey) : id;
  };

  return (
    <aside
      aria-label={t("editor.aiAssist")}
      className="flex h-[28rem] min-w-0 flex-col overflow-hidden rounded-xl border border-hairline bg-card xl:h-full xl:min-h-0"
    >
      {/* Top Header Bar */}
      <div className="flex shrink-0 items-center justify-between gap-2 border-b border-hairline bg-sidebar/40 px-3.5 py-2">
        <div className="flex min-w-0 items-center gap-2">
          <BrandLogo className="h-4 w-4 shrink-0" />
          <h2 className="truncate text-xs font-semibold text-fg">{t("editor.aiAssist")}</h2>
          <Badge className="shrink-0 font-mono text-[10px]">
            {selectionChars > 0
              ? zh
                ? `已选 ${selectionChars} 字`
                : `${selectionChars} selected`
              : zh
                ? "全文"
                : "Full doc"}
          </Badge>
        </div>
        <div className="flex shrink-0 items-center gap-1">
          {turns.length > 0 && (
            <Button
              type="button"
              variant="ghost"
              size="icon"
              className="h-6 w-6"
              aria-label={zh ? "清空对话" : "Clear history"}
              title={zh ? "清空对话" : "Clear history"}
              onClick={() => setTurns([])}
            >
              <RotateCcw className="h-3.5 w-3.5" />
            </Button>
          )}
          <Button
            type="button"
            aria-label={t("shell.cancel")}
            variant="ghost"
            size="icon"
            className="h-6 w-6"
            onClick={onClose}
          >
            <X className="h-3.5 w-3.5" />
          </Button>
        </div>
      </div>

      {/* Scrollable DeepSeek-style Conversation / Draft Feed */}
      <div ref={feedRef} className="flex-1 space-y-4 overflow-y-auto px-3.5 py-4">
        {turns.length === 0 && !pending ? (
          <div className="flex h-full flex-col justify-center space-y-4 py-4">
            <div className="space-y-1.5 text-center">
              <div className="mx-auto flex h-9 w-9 items-center justify-center rounded-xl border border-hairline bg-sidebar/70">
                <Sparkles className="h-4 w-4 text-fg-secondary" />
              </div>
              <p className="text-xs font-medium text-fg">
                {zh ? "选中段落或直接针对全文发起协作" : "Select text or work on the full document"}
              </p>
              <p className="text-[11px] leading-relaxed text-fg-muted">
                {zh ? "点击下方快捷指令一键生成，或在底部输入框补充要求。" : "Pick a quick action below or add custom instructions in the composer."}
              </p>
            </div>

            <div className="grid grid-cols-2 gap-1.5">
              {STARTER_ACTIONS.map((id) => {
                const meta = ACTION_META.find((item) => item.id === id);
                if (!meta) return null;
                const Icon = meta.icon;
                return (
                  <button
                    key={id}
                    type="button"
                    onClick={() => {
                      setAction(id);
                      void generate(id, "");
                    }}
                    className="group flex cursor-pointer items-start gap-2 rounded-xl border border-hairline bg-sidebar/30 p-2.5 text-left transition-colors hover:border-hairline-strong hover:bg-sidebar/70"
                  >
                    <Icon className="mt-0.5 h-3.5 w-3.5 shrink-0 text-fg-muted group-hover:text-fg" />
                    <span className="min-w-0">
                      <span className="block truncate text-[11.5px] font-medium text-fg">
                        {t(meta.labelKey)}
                      </span>
                      <span className="mt-0.5 block line-clamp-1 text-[10px] text-fg-muted">
                        {zh ? meta.descZh : meta.descEn}
                      </span>
                    </span>
                  </button>
                );
              })}
            </div>
          </div>
        ) : (
          <>
            {turns.map((turn) => (
              <div key={turn.id} className="space-y-3">
                {/* User Turn Pill (Right-aligned, matching ChatMessageItem) */}
                <div className="flex justify-end">
                  <div className="max-w-[88%] rounded-2xl rounded-tr-sm bg-muted/85 px-3 py-2 text-xs text-fg">
                    <div className="flex items-center gap-1.5 font-medium">
                      <span>{actionLabel(turn.action)}</span>
                      <span className="font-mono text-[10px] text-fg-muted">
                        · {turn.selected ? (zh ? `${turn.selectionChars} 字选区` : `${turn.selectionChars}ch`) : (zh ? "全文" : "Full")}
                      </span>
                    </div>
                    {turn.instruction && (
                      <p className="mt-1 whitespace-pre-wrap text-[11.5px] leading-relaxed text-fg-secondary">
                        {turn.instruction}
                      </p>
                    )}
                  </div>
                </div>

                {/* Assistant Markdown Turn + Direct Apply Actions */}
                <div className="space-y-2">
                  <div className="rounded-xl border border-hairline bg-sidebar/25 px-3 py-2.5">
                    <MarkdownRenderer content={turn.text} />
                  </div>
                  <div className="flex flex-wrap items-center gap-1.5">
                    {turn.selected && (
                      <Button
                        type="button"
                        variant="primary"
                        size="sm"
                        className="h-7 rounded-full px-2.5 text-[11px]"
                        onClick={() => applyTurn(turn, true)}
                      >
                        <Replace className="h-3 w-3" />
                        {t("editor.replaceSelection")}
                      </Button>
                    )}
                    <Button
                      type="button"
                      variant={turn.selected ? "secondary" : "primary"}
                      size="sm"
                      className="h-7 rounded-full px-2.5 text-[11px]"
                      onClick={() => applyTurn(turn, false)}
                    >
                      <FilePlus2 className="h-3 w-3" />
                      {t("editor.insertDraft")}
                    </Button>
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      className="h-7 rounded-full px-2 text-[11px]"
                      onClick={() => void copyTurn(turn)}
                    >
                      {copiedId === turn.id ? (
                        <Check className="h-3 w-3 text-delta-reused" />
                      ) : (
                        <Copy className="h-3 w-3" />
                      )}
                      {copiedId === turn.id ? (zh ? "已复制" : "Copied") : (zh ? "复制" : "Copy")}
                    </Button>
                  </div>
                </div>
              </div>
            ))}

            {pending && (
              <div className="flex items-center gap-2 rounded-xl border border-hairline bg-sidebar/30 px-3 py-2.5 text-xs">
                <Loader2 className="h-3.5 w-3.5 animate-spin text-delta-shifted" />
                <span className="thinking-shimmer font-medium">{t("editor.aiRunning")}</span>
              </div>
            )}
          </>
        )}
      </div>

      {/* Bottom DeepSeek-Style Floating Rounded Composer */}
      <div className="shrink-0 px-3 pb-3 pt-1">
        <div
          onClick={(e) => {
            if (e.target === e.currentTarget) textareaRef.current?.focus();
          }}
          className="rounded-[18px] border border-hairline-strong/80 bg-canvas/90 shadow-[0_6px_20px_rgba(0,0,0,0.05)] transition-shadow focus-within:border-hairline-strong focus-within:shadow-[0_8px_24px_rgba(0,0,0,0.08)] dark:shadow-[0_8px_24px_rgba(0,0,0,0.4)]"
        >
          {/* Auto-growing mirror textarea */}
          <div className="relative w-full">
            <textarea
              ref={textareaRef}
              rows={1}
              value={instruction}
              maxLength={2000}
              onChange={(e) => setInstruction(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
                  e.preventDefault();
                  void generate();
                }
              }}
              placeholder={t("editor.aiPlaceholder")}
              className="absolute inset-0 h-full w-full resize-none bg-transparent px-3.5 pb-1 pt-2.5 text-[13px] leading-5 text-fg placeholder:text-fg-muted focus:outline-none"
            />
            <div
              aria-hidden="true"
              className="pointer-events-none invisible max-h-[110px] min-h-[40px] w-full overflow-y-auto whitespace-pre-wrap break-words px-3.5 pb-1 pt-2.5 text-[13px] leading-5"
            >
              {`${instruction || " "}\n`}
            </div>
          </div>

          {/* Bottom Controls Row: Mode Selector + Circular Send Button */}
          <div className="flex items-center justify-between gap-2 px-2.5 pb-2 pt-1">
            <div className="min-w-0 flex-1 max-w-[170px]">
              <OptionSelect
                ariaLabel={t("editor.aiAssist")}
                size="sm"
                value={action}
                onValueChange={(next) => setAction(next as EditorAssistPayload["action"])}
                options={ACTION_META.map((item) => {
                  const Icon = item.icon;
                  return {
                    value: item.id,
                    label: t(item.labelKey),
                    description: zh ? item.descZh : item.descEn,
                    icon: <Icon className="h-3.5 w-3.5 text-fg-muted" />,
                  };
                })}
              />
            </div>

            <button
              type="button"
              disabled={pending}
              onClick={() => void generate()}
              aria-label={t("editor.generateDraft")}
              title={t("editor.generateDraft")}
              className={cn(
                "flex h-8 w-8 shrink-0 cursor-pointer items-center justify-center rounded-full bg-accent text-accent-fg shadow-xs transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-40",
              )}
            >
              {pending ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <ArrowUp className="h-4 w-4" />}
            </button>
          </div>
        </div>
      </div>
    </aside>
  );
}
