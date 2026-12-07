import { useI18n } from "@/i18n";
import { Skeleton } from "./Skeleton";

/** First-screen placeholder for `/` and `/login`, matching the split sign-in layout. */
export function LoginSkeleton() {
  const { t } = useI18n();
  return (
    <div
      role="status"
      aria-busy="true"
      aria-label={t("common.loading")}
      data-testid="login-skeleton"
      className="relative flex min-h-dvh w-full flex-col bg-canvas text-fg"
    >
      <div className="grid w-full flex-1 grid-cols-1 lg:grid-cols-[1.06fr_1fr]">
        <aside className="relative hidden flex-col justify-between overflow-hidden border-r border-hairline bg-gradient-to-br from-[#f8fafd] via-[#f1f5fb] to-[#e9effa] px-8 py-7 dark:border-white/[0.08] dark:from-[#080a0f] dark:via-[#06070a] dark:to-[#0b0e16] lg:flex xl:px-10">
          <div className="flex items-center gap-2.5">
            <Skeleton className="h-7 w-7 rounded-lg" />
            <Skeleton className="h-4 w-24" />
            <Skeleton className="h-5 w-12 rounded-full" />
          </div>
          <div className="mx-auto flex w-full flex-1 flex-col justify-center gap-7 py-5">
            <Skeleton className="mx-auto h-52 w-full max-w-[640px] rounded-2xl" />
            <div className="mx-auto w-full max-w-md space-y-2.5">
              <Skeleton className="mx-auto h-5 w-56" />
              <Skeleton className="mx-auto h-3 w-72 max-w-full" />
              <Skeleton className="mx-auto h-3 w-48" />
            </div>
            <div className="mx-auto grid w-full max-w-lg grid-cols-3 gap-2.5">
              <Skeleton className="h-20 rounded-xl" />
              <Skeleton className="h-20 rounded-xl" />
              <Skeleton className="h-20 rounded-xl" />
            </div>
          </div>
          <div className="flex justify-center">
            <Skeleton className="h-3 w-28" />
          </div>
        </aside>

        <main className="relative flex flex-col justify-between px-4 py-4 sm:px-10 sm:py-6">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2 lg:invisible">
              <Skeleton className="h-6 w-6 rounded-lg" />
              <Skeleton className="h-4 w-20" />
            </div>
            <div className="flex items-center gap-1.5">
              <Skeleton className="h-8 w-16 rounded-lg" />
              <Skeleton className="h-8 w-8 rounded-lg" />
            </div>
          </div>
          <div className="mx-auto my-auto w-full max-w-[392px] space-y-5 py-6 sm:py-8">
            <div className="space-y-2">
              <Skeleton className="h-7 w-48" />
              <Skeleton className="h-3.5 w-full" />
              <Skeleton className="h-3.5 w-4/5" />
            </div>
            <Skeleton className="h-10 w-full rounded-xl" />
            <div className="space-y-1.5">
              <Skeleton className="h-3 w-12" />
              <Skeleton className="h-9 w-full rounded-md" />
            </div>
            <div className="space-y-1.5">
              <Skeleton className="h-3 w-16" />
              <Skeleton className="h-9 w-full rounded-md" />
            </div>
            <Skeleton className="h-11 w-full rounded-xl" />
          </div>
          <div className="flex justify-end">
            <Skeleton className="h-3 w-32" />
          </div>
        </main>
      </div>
    </div>
  );
}
