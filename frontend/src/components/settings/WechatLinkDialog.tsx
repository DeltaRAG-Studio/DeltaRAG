import { useEffect, useState } from "react";
import { api } from "@/api/client";
import { Button, Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle, Input } from "@/components/ui/primitives";
import { useI18n } from "@/i18n";

type Link = Awaited<ReturnType<typeof api.startWeChatLink>>;
type Status = Awaited<ReturnType<typeof api.pollWeChatLink>>["status"];

export function WechatLinkDialog({ link, onClose, onConnected }: {
  link: Link;
  onClose: () => void;
  onConnected: () => void;
}) {
  const { t } = useI18n();
  const [status, setStatus] = useState<Status>("waiting");
  const [error, setError] = useState("");
  const [input, setInput] = useState("");
  const [attempt, setAttempt] = useState({ code: "" });

  useEffect(() => {
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    async function poll(code: string) {
      try {
        const result = await api.pollWeChatLink(link.link_id, code, controller.signal);
        if (controller.signal.aborted) return;
        setStatus(result.status);
        if (result.status === "connected") onConnected();
        if (result.status === "waiting" || result.status === "scanned" || result.status === "verifying") {
          timer = setTimeout(() => void poll(""), 1200);
        }
      } catch (err) {
        if (!controller.signal.aborted) setError(err instanceof Error ? err.message : String(err));
      }
    }
    void poll(attempt.code);
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [attempt, link.link_id, onConnected]);

  const statusText = {
    waiting: t("im.wechat.waiting"), scanned: t("im.wechat.scanned"),
    verification_required: t("im.wechat.pin"), verifying: t("im.wechat.scanned"),
    connected: t("im.wechat.connected"), expired: t("im.wechat.expired"),
  }[status];

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="sm:max-w-sm">
        <DialogHeader>
          <DialogTitle>{t("im.wechat.scan")}</DialogTitle>
          <DialogDescription>{t("im.hint.wechat")}</DialogDescription>
        </DialogHeader>
        {status !== "expired" && !error && (
          <img src={link.qr_image} alt={t("im.wechat.scan")} className="mx-auto w-52 max-w-full rounded-lg bg-white" />
        )}
        <p role="status" className={`text-center text-sm ${error ? "text-delta-danger" : "text-fg-secondary"}`}>
          {error || statusText}
        </p>
        {status === "verification_required" && !error && (
          <form className="flex gap-2" onSubmit={(event) => {
            event.preventDefault();
            if (/^[0-9]{4,8}$/.test(input)) {
              setAttempt({ code: input });
              setInput("");
            }
          }}>
            <Input aria-label={t("im.wechat.pin")} inputMode="numeric" autoComplete="one-time-code" value={input}
              onChange={(event) => setInput(event.target.value.replace(/[^0-9]/g, "").slice(0, 8))} />
            <Button type="submit" variant="primary" disabled={!/^[0-9]{4,8}$/.test(input)}>{t("im.wechat.verify")}</Button>
          </form>
        )}
        <Button type="button" variant="ghost" onClick={onClose}>{t("shell.cancel")}</Button>
      </DialogContent>
    </Dialog>
  );
}
