import { cn } from "@/lib/utils";

const MARKS = {
  github: "/brands/github-mark.png",
  google: "/brands/google.svg",
  passkey: "/brands/passkey.svg",
  telegram: "/brands/telegram.svg",
  feishu: "/brands/feishu.ico",
  wechat: "/brands/wechat.png",
  qq: "/brands/qq.png",
} as const;

const MONOCHROME = new Set<keyof typeof MARKS>(["github", "passkey"]);

export function OfficialMark({
  name,
  className,
}: {
  name: keyof typeof MARKS;
  className?: string;
}) {
  return (
    <img
      src={MARKS[name]}
      alt=""
      draggable={false}
      className={cn(
        "h-4 w-4 shrink-0 object-contain",
        MONOCHROME.has(name) && "dark:invert",
        className,
      )}
    />
  );
}
