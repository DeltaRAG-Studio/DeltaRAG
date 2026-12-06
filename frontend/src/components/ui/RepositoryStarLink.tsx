import { useQuery } from "@tanstack/react-query";
import { ArrowUpRight, Star } from "lucide-react";
import { api } from "@/api/client";
import { GITHUB_REPO_URL } from "@/components/settings/aboutContent";
import { useI18n } from "@/i18n";
import { cn } from "@/lib/utils";

export function RepositoryStarLink({ detailed = false }: { detailed?: boolean }) {
  const { locale, t } = useI18n();
  const { data } = useQuery({
    queryKey: ["repository-info"],
    queryFn: api.getRepositoryInfo,
    staleTime: 5 * 60 * 1000,
  });
  const count = data?.stars == null ? null : new Intl.NumberFormat(locale).format(data.stars);
  return (
    <a
      href={data?.repo_url || GITHUB_REPO_URL}
      target="_blank"
      rel="noreferrer"
      aria-label={[t("about.starOnGithub"), count].filter(Boolean).join(" · ")}
      className={cn(
        "inline-flex shrink-0 items-center gap-1.5 border border-hairline bg-card/80 font-medium text-fg-secondary transition-colors hover:border-hairline-strong hover:text-fg",
        detailed
          ? "min-h-8 rounded-lg px-3 text-xs"
          : "h-6 rounded-full px-2 text-[11px] shadow-2xs dark:border-white/12 dark:bg-white/[0.05] dark:text-neutral-300 dark:hover:text-white",
      )}
    >
      <Star className={cn("text-amber-500", detailed ? "size-3.5" : "size-3")} />
      {(detailed || count == null) && <span>{detailed ? t("about.starOnGithub") : "GitHub"}</span>}
      {count != null && <span className="font-mono tabular-nums">{count}</span>}
      {detailed && <ArrowUpRight className="size-3 shrink-0 opacity-70" />}
    </a>
  );
}
