import type { HTMLAttributes } from "react";
import { cn } from "@/lib/utils";

export function Skeleton({ className, ...props }: HTMLAttributes<HTMLDivElement>) {
  return (
    <div
      aria-hidden="true"
      className={cn("skeleton-shimmer rounded-md", className)}
      {...props}
    />
  );
}

export function SkeletonText({
  lines = 3,
  className,
}: {
  lines?: number;
  className?: string;
}) {
  const widths = ["w-full", "w-[92%]", "w-[74%]", "w-[85%]", "w-[62%]"];
  return (
    <div className={cn("space-y-2", className)} aria-hidden="true">
      {Array.from({ length: lines }).map((_, idx) => (
        <Skeleton key={idx} className={cn("h-3", widths[idx % widths.length])} />
      ))}
    </div>
  );
}

export function KpiCardsSkeleton({ count = 4 }: { count?: number }) {
  return (
    <div
      aria-busy="true"
      aria-label="Loading metrics"
      className={cn(
        "grid grid-cols-2 gap-2.5 sm:gap-3",
        count >= 4 ? "lg:grid-cols-4" : "lg:grid-cols-3",
      )}
    >
      {Array.from({ length: count }).map((_, idx) => (
        <div
          key={idx}
          className="rounded-xl border border-hairline bg-card p-3 sm:p-4 space-y-3"
        >
          <div className="flex items-center justify-between gap-2">
            <Skeleton className="h-3 w-20" />
            <Skeleton className="h-4 w-4 rounded-full" />
          </div>
          <Skeleton className="h-7 w-24" />
          <Skeleton className="h-2.5 w-32" />
        </div>
      ))}
    </div>
  );
}

export function TableRowsSkeleton({
  rows = 6,
  withAvatar = true,
}: {
  rows?: number;
  withAvatar?: boolean;
}) {
  return (
    <div
      aria-busy="true"
      aria-label="Loading list"
      className="divide-y divide-hairline"
    >
      {Array.from({ length: rows }).map((_, idx) => (
        <div
          key={idx}
          className="flex items-center justify-between gap-4 px-4 py-3.5"
        >
          <div className="flex min-w-0 flex-1 items-center gap-3">
            {withAvatar && <Skeleton className="h-9 w-9 shrink-0 rounded-lg" />}
            <div className="min-w-0 flex-1 space-y-2">
              <Skeleton className={cn("h-3.5", idx % 2 === 0 ? "w-56 max-w-[65%]" : "w-44 max-w-[55%]")} />
              <Skeleton className="h-2.5 w-36 max-w-[45%]" />
            </div>
          </div>
          <div className="hidden sm:flex items-center gap-2">
            <Skeleton className="h-5 w-14 rounded-full" />
            <Skeleton className="h-5 w-20 rounded-md" />
          </div>
          <div className="flex shrink-0 items-center gap-1.5">
            <Skeleton className="h-7 w-16 rounded-md" />
            <Skeleton className="h-7 w-7 rounded-md" />
          </div>
        </div>
      ))}
    </div>
  );
}

export function CardGridSkeleton({
  count = 6,
  colsClassName = "grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3",
}: {
  count?: number;
  colsClassName?: string;
}) {
  return (
    <div
      aria-busy="true"
      aria-label="Loading cards"
      className={cn("grid", colsClassName)}
    >
      {Array.from({ length: count }).map((_, idx) => (
        <div
          key={idx}
          className="rounded-xl border border-hairline bg-card p-4 space-y-3.5"
        >
          <div className="flex items-start justify-between gap-3">
            <div className="flex items-center gap-2.5 min-w-0 flex-1">
              <Skeleton className="h-9 w-9 shrink-0 rounded-lg" />
              <div className="space-y-1.5 min-w-0 flex-1">
                <Skeleton className="h-3.5 w-28" />
                <Skeleton className="h-2.5 w-20" />
              </div>
            </div>
            <Skeleton className="h-6 w-14 rounded-full" />
          </div>
          <SkeletonText lines={2} />
          <div className="flex items-center justify-between border-t border-hairline pt-3">
            <Skeleton className="h-3 w-24" />
            <Skeleton className="h-7 w-16 rounded-md" />
          </div>
        </div>
      ))}
    </div>
  );
}

export function SettingsSkeleton({ sections = 3 }: { sections?: number }) {
  return (
    <div aria-busy="true" aria-label="Loading settings" className="space-y-6">
      {Array.from({ length: sections }).map((_, idx) => (
        <div
          key={idx}
          className="space-y-4 border-t border-hairline pt-6 first:border-t-0 first:pt-0"
        >
          <div className="flex items-center justify-between gap-3">
            <div className="space-y-1.5">
              <Skeleton className="h-4 w-40" />
              <Skeleton className="h-3 w-72 max-w-[80vw]" />
            </div>
            <Skeleton className="h-8 w-20 rounded-md" />
          </div>
          <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-2 lg:grid-cols-3">
            <div className="space-y-1.5">
              <Skeleton className="h-3 w-16" />
              <Skeleton className="h-9 w-full rounded-md" />
            </div>
            <div className="space-y-1.5">
              <Skeleton className="h-3 w-20" />
              <Skeleton className="h-9 w-full rounded-md" />
            </div>
            <div className="space-y-1.5">
              <Skeleton className="h-3 w-24" />
              <Skeleton className="h-9 w-full rounded-md" />
            </div>
          </div>
        </div>
      ))}
    </div>
  );
}

export function ChatMessagesSkeleton() {
  return (
    <div aria-busy="true" aria-label="Loading messages" className="mx-auto max-w-3xl space-y-5 px-4 py-6">
      <div className="flex justify-end">
        <Skeleton className="h-12 w-64 max-w-[75%] rounded-2xl" />
      </div>
      <div className="flex items-start gap-3">
        <Skeleton className="h-7 w-7 shrink-0 rounded-full" />
        <div className="flex-1 space-y-2.5 pt-1">
          <Skeleton className="h-3.5 w-32" />
          <SkeletonText lines={4} />
        </div>
      </div>
      <div className="flex justify-end">
        <Skeleton className="h-10 w-52 max-w-[65%] rounded-2xl" />
      </div>
      <div className="flex items-start gap-3">
        <Skeleton className="h-7 w-7 shrink-0 rounded-full" />
        <div className="flex-1 space-y-2.5 pt-1">
          <Skeleton className="h-3.5 w-24" />
          <SkeletonText lines={3} />
        </div>
      </div>
    </div>
  );
}

export function VisualizationSkeleton() {
  return (
    <div aria-busy="true" aria-label="Loading visualization" className="space-y-4">
      <KpiCardsSkeleton count={4} />
      <div className="rounded-xl border border-hairline bg-card p-4 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Skeleton className="h-8 w-36 rounded-lg" />
            <Skeleton className="h-8 w-36 rounded-lg" />
          </div>
          <div className="flex items-center gap-2">
            <Skeleton className="h-7 w-20 rounded-full" />
            <Skeleton className="h-7 w-20 rounded-full" />
            <Skeleton className="h-7 w-20 rounded-full" />
          </div>
        </div>
        <Skeleton className="h-[380px] w-full rounded-xl" />
      </div>
    </div>
  );
}

export function PageSkeleton() {
  return (
    <div
      role="status"
      aria-busy="true"
      aria-label="Loading page"
      className="mx-auto w-full max-w-[1440px] space-y-5 px-3.5 py-4 sm:px-6 sm:py-5"
    >
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="space-y-2">
          <Skeleton className="h-6 w-44" />
          <Skeleton className="h-3.5 w-72 max-w-[80vw]" />
        </div>
        <div className="flex items-center gap-2">
          <Skeleton className="h-8 w-24 rounded-md" />
          <Skeleton className="h-8 w-28 rounded-md" />
        </div>
      </div>
      <KpiCardsSkeleton count={4} />
      <div className="overflow-hidden rounded-xl border border-hairline bg-card">
        <div className="flex items-center justify-between border-b border-hairline px-4 py-3">
          <Skeleton className="h-4 w-32" />
          <Skeleton className="h-7 w-24 rounded-md" />
        </div>
        <TableRowsSkeleton rows={5} />
      </div>
    </div>
  );
}

export function SidebarChatListSkeleton({ rows = 4 }: { rows?: number }) {
  const widths = ["w-[82%]", "w-[68%]", "w-[90%]", "w-[74%]", "w-[60%]"];
  return (
    <div aria-busy="true" aria-label="Loading conversations" className="space-y-1.5 py-1">
      <Skeleton className="mx-2 h-2.5 w-12" />
      {Array.from({ length: rows }).map((_, idx) => (
        <div key={idx} className="px-2 py-1">
          <Skeleton className={cn("h-3", widths[idx % widths.length])} />
        </div>
      ))}
    </div>
  );
}

export function SidebarSkeleton({ collapsed = false }: { collapsed?: boolean }) {
  const navWidths = ["w-20", "w-24", "w-16", "w-28", "w-20", "w-24", "w-18", "w-22"];
  return (
    <aside
      aria-hidden="true"
      className={cn(
        "hidden md:flex h-full shrink-0 flex-col rounded-2xl border border-hairline bg-card/95 backdrop-blur-md shadow-[0_2px_12px_rgba(0,0,0,0.04)] dark:shadow-[0_6px_24px_rgba(0,0,0,0.35)] overflow-hidden",
        collapsed ? "w-[62px]" : "w-[228px]",
      )}
    >
      {/* Brand Row */}
      <div
        className={cn(
          "flex h-13 shrink-0 items-center px-3",
          collapsed ? "justify-center" : "justify-between",
        )}
      >
        <div className="flex items-center gap-2.5">
          <Skeleton className="h-7 w-7 shrink-0 rounded-lg" />
          {!collapsed && <Skeleton className="h-4 w-20" />}
        </div>
        {!collapsed && <Skeleton className="h-6 w-6 rounded-lg" />}
      </div>

      {/* Workspace Switcher */}
      {!collapsed && (
        <div className="px-2.5 pb-2">
          <div className="flex items-center justify-between rounded-xl border border-hairline bg-sidebar/70 px-2.5 py-2">
            <div className="flex items-center gap-2">
              <Skeleton className="h-3.5 w-3.5 rounded" />
              <Skeleton className="h-3 w-24" />
            </div>
            <Skeleton className="h-3 w-3 rounded" />
          </div>
        </div>
      )}

      {/* Primary Navigation + Recent Chats */}
      <div className="flex-1 space-y-1 overflow-hidden px-2 py-1.5">
        {navWidths.map((width, idx) => (
          <div key={idx}>
            <div
              className={cn(
                "flex items-center gap-2.5 rounded-xl px-2.5 py-2",
                collapsed && "justify-center px-0",
              )}
            >
              <Skeleton className="h-4 w-4 shrink-0 rounded" />
              {!collapsed && <Skeleton className={cn("h-3.5", width)} />}
            </div>
            {!collapsed && idx === 6 && (
              <div className="mb-1 ml-3 mt-0.5 border-l border-hairline pl-2">
                <SidebarChatListSkeleton rows={3} />
              </div>
            )}
          </div>
        ))}
      </div>

      {/* Bottom User Footer */}
      <div className="border-t border-hairline p-2">
        <div
          className={cn(
            "flex items-center gap-2.5 rounded-xl p-1.5",
            collapsed && "justify-center px-0",
          )}
        >
          <Skeleton className="h-8 w-8 shrink-0 rounded-full" />
          {!collapsed && (
            <div className="min-w-0 flex-1 space-y-1.5">
              <div className="flex items-center gap-1.5">
                <Skeleton className="h-3 w-20" />
                <Skeleton className="h-3.5 w-10 rounded" />
              </div>
              <Skeleton className="h-2.5 w-28" />
            </div>
          )}
        </div>
      </div>
    </aside>
  );
}

export function AuthBootSkeleton() {
  return (
    <div
      role="status"
      aria-busy="true"
      aria-label="Initializing workspace"
      className="flex h-dvh w-full gap-0 md:gap-2.5 overflow-hidden bg-sidebar/90 dark:bg-[#0d0e11] p-0 md:p-2.5 text-fg"
    >
      {/* Floating Rounded-Rectangle Left Sidebar Skeleton */}
      <SidebarSkeleton />

      {/* Main Workspace Shell Skeleton */}
      <div className="flex min-w-0 flex-1 flex-col overflow-hidden bg-canvas md:rounded-2xl md:border md:border-hairline shadow-[0_2px_12px_rgba(0,0,0,0.03)]">
        <header className="flex h-12 shrink-0 items-center justify-between border-b border-hairline bg-card/75 px-3.5 sm:px-5">
          <div className="flex items-center gap-2.5">
            <Skeleton className="h-7 w-7 rounded-lg md:hidden" />
            <Skeleton className="h-6 w-28 rounded-md" />
            <Skeleton className="hidden sm:block h-7 w-40 rounded-lg" />
          </div>
          <div className="flex items-center gap-2">
            <Skeleton className="hidden sm:block h-7 w-24 rounded-lg" />
            <Skeleton className="h-7 w-7 rounded-lg" />
            <Skeleton className="h-7 w-7 rounded-lg" />
          </div>
        </header>
        <div className="min-h-0 flex-1 overflow-hidden">
          <PageSkeleton />
        </div>
      </div>
    </div>
  );
}
