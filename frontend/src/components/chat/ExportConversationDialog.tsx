import { useState } from "react";
import { toast } from "sonner";
import type { ChatMessage } from "@/api/types";
import {
  Button,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/primitives";
import { useI18n } from "@/i18n";

type ExportFormat = "txt" | "json" | "md";

function safeFilename(title: string, extension: string): string {
  const stem = title.replace(/[\\/:*?"<>|]+/g, " ").trim().slice(0, 80) || "conversation";
  return `${stem}.${extension}`;
}

function buildExport(
  title: string,
  messages: ChatMessage[],
  format: ExportFormat,
  includeUser: boolean,
  includeAssistant: boolean,
): { filename: string; mime: string; body: string } {
  const selected = messages.filter(
    (message) =>
      (includeUser && message.role === "user") ||
      (includeAssistant && message.role === "assistant"),
  );
  if (format === "json") {
    return {
      filename: safeFilename(title, "json"),
      mime: "application/json",
      body: JSON.stringify(
        {
          title,
          exported_at: new Date().toISOString(),
          messages: selected.map((message) => ({
            role: message.role,
            content: message.content,
            created_at: message.created_at,
          })),
        },
        null,
        2,
      ),
    };
  }
  const blocks = selected.map((message) => {
    const heading = message.role === "user" ? "User" : "Assistant";
    return format === "md" ? `## ${heading}\n\n${message.content}` : `[${heading}]\n${message.content}`;
  });
  return {
    filename: safeFilename(title, format === "md" ? "md" : "txt"),
    mime: format === "md" ? "text/markdown" : "text/plain",
    body: `# ${title}\n\n${blocks.join("\n\n")}\n`,
  };
}

export function ExportConversationDialog({
  open,
  onOpenChange,
  title,
  messages,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: string;
  messages: ChatMessage[];
}) {
  const { t } = useI18n();
  const [format, setFormat] = useState<ExportFormat>("md");
  const [includeUser, setIncludeUser] = useState(true);
  const [includeAssistant, setIncludeAssistant] = useState(true);

  const download = () => {
    if (!includeUser && !includeAssistant) return;
    const file = buildExport(title, messages, format, includeUser, includeAssistant);
    const blob = new Blob([file.body], { type: `${file.mime};charset=utf-8` });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = file.filename;
    link.click();
    URL.revokeObjectURL(url);
    toast.success(t("chat.exportDone"));
    onOpenChange(false);
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{t("chat.exportTitle")}</DialogTitle>
          <DialogDescription>{title}</DialogDescription>
        </DialogHeader>
        <div className="space-y-3">
          <div className="flex flex-wrap gap-2">
            {(
              [
                ["txt", t("chat.exportTxt")],
                ["json", t("chat.exportJson")],
                ["md", t("chat.exportMarkdown")],
              ] as const
            ).map(([value, label]) => (
              <button
                key={value}
                type="button"
                onClick={() => setFormat(value)}
                className={
                  format === value
                    ? "cursor-pointer rounded-lg border border-fg bg-muted px-3 py-1.5 text-xs font-medium text-fg"
                    : "cursor-pointer rounded-lg border border-hairline px-3 py-1.5 text-xs text-fg-secondary hover:bg-muted"
                }
              >
                {label}
              </button>
            ))}
          </div>
          <label className="flex items-center gap-2 text-sm text-fg">
            <input
              type="checkbox"
              checked={includeUser}
              onChange={(event) => setIncludeUser(event.target.checked)}
            />
            {t("chat.exportIncludeUser")}
          </label>
          <label className="flex items-center gap-2 text-sm text-fg">
            <input
              type="checkbox"
              checked={includeAssistant}
              onChange={(event) => setIncludeAssistant(event.target.checked)}
            />
            {t("chat.exportIncludeAssistant")}
          </label>
          <div className="flex justify-end gap-2 pt-1">
            <Button type="button" variant="ghost" onClick={() => onOpenChange(false)}>
              {t("shell.cancel")}
            </Button>
            <Button
              type="button"
              variant="primary"
              disabled={!includeUser && !includeAssistant}
              onClick={download}
            >
              {t("chat.export")}
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}
