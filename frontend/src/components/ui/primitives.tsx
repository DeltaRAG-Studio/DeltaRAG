import * as DialogPrimitive from "@radix-ui/react-dialog";
import * as TabsPrimitive from "@radix-ui/react-tabs";
import { cva, type VariantProps } from "class-variance-authority";
import { ArrowUpDown, CheckCircle2, Archive, Loader2, PlusCircle, X } from "lucide-react";
import * as React from "react";
import type { DiffAction, TocDiffStatus } from "@/api/types";
import { DialogMarkdown, looksLikeMarkdown } from "@/components/ui/DialogMarkdown";
import { useI18n, type MessageKey } from "@/i18n";
import { cn } from "@/lib/utils";

/* ---------------- Button ---------------- */

const buttonVariants = cva(
  "inline-flex items-center justify-center gap-1.5 whitespace-nowrap rounded-md text-[13px] font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-fg/20 disabled:pointer-events-none disabled:opacity-45 cursor-pointer select-none",
  {
    variants: {
      variant: {
        primary: "bg-accent text-accent-fg hover:opacity-90 shadow-xs",
        secondary:
          "bg-card text-fg border border-hairline hover:border-hairline-strong hover:bg-elevated",
        ghost: "text-fg-secondary hover:text-fg hover:bg-muted/70",
        danger:
          "bg-delta-danger/10 text-delta-danger border border-delta-danger/25 hover:bg-delta-danger/18",
      },
      size: {
        sm: "h-7 px-2.5 text-xs",
        md: "h-8 px-3",
        lg: "h-9 px-4 text-sm",
        icon: "h-8 w-8",
      },
    },
    defaultVariants: {
      variant: "secondary",
      size: "md",
    },
  },
);

export interface ButtonProps
  extends React.ButtonHTMLAttributes<HTMLButtonElement>,
    VariantProps<typeof buttonVariants> {}

export const Button = React.forwardRef<HTMLButtonElement, ButtonProps>(
  ({ className, variant, size, ...props }, ref) => (
    <button
      ref={ref}
      className={cn(buttonVariants({ variant, size }), className)}
      {...props}
    />
  ),
);
Button.displayName = "Button";

/* ---------------- Card ---------------- */

export function Card({
  className,
  ...props
}: React.HTMLAttributes<HTMLDivElement>) {
  return (
    <div
      className={cn(
        "rounded-lg border border-hairline bg-card transition-colors",
        className,
      )}
      {...props}
    />
  );
}

/* ---------------- Input / Textarea ---------------- */

export const Input = React.forwardRef<
  HTMLInputElement,
  React.InputHTMLAttributes<HTMLInputElement>
>(({ className, ...props }, ref) => (
  <input
    ref={ref}
    className={cn(
      "flex h-9 sm:h-8 w-full rounded-md border border-hairline bg-canvas px-2.5 text-base sm:text-[13px] text-fg placeholder:text-fg-muted focus:border-hairline-strong focus:outline-none focus:ring-2 focus:ring-fg/10 disabled:opacity-50",
      className,
    )}
    {...props}
  />
));
Input.displayName = "Input";

export const Textarea = React.forwardRef<
  HTMLTextAreaElement,
  React.TextareaHTMLAttributes<HTMLTextAreaElement>
>(({ className, ...props }, ref) => (
  <textarea
    ref={ref}
    className={cn(
      "flex min-h-[84px] w-full rounded-md border border-hairline bg-canvas px-3 py-2 text-base sm:text-[13px] text-fg placeholder:text-fg-muted focus:border-hairline-strong focus:outline-none focus:ring-2 focus:ring-fg/10 disabled:opacity-50",
      className,
    )}
    {...props}
  />
));
Textarea.displayName = "Textarea";

/* ---------------- Badge & Delta Semantic Badge ---------------- */

export function Badge({
  className,
  ...props
}: React.HTMLAttributes<HTMLSpanElement>) {
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[11px] font-medium border border-hairline bg-muted/60 text-fg-secondary",
        className,
      )}
      {...props}
    />
  );
}

type DeltaState = DiffAction | TocDiffStatus | "split" | "merged";

const DELTA_STYLES: Record<
  DeltaState,
  { key: MessageKey; cls: string; icon: React.ComponentType<{ className?: string }> }
> = {
  reused: {
    key: "delta.reused",
    cls: "border-delta-reused/25 bg-delta-reused/10 text-delta-reused",
    icon: CheckCircle2,
  },
  unchanged: {
    key: "delta.unchanged",
    cls: "border-delta-reused/25 bg-delta-reused/10 text-delta-reused",
    icon: CheckCircle2,
  },
  shifted: {
    key: "delta.shifted",
    cls: "border-delta-shifted/25 bg-delta-shifted/10 text-delta-shifted",
    icon: ArrowUpDown,
  },
  split: {
    key: "delta.split",
    cls: "border-delta-shifted/25 bg-delta-shifted/10 text-delta-shifted",
    icon: ArrowUpDown,
  },
  merged: {
    key: "delta.merged",
    cls: "border-delta-shifted/25 bg-delta-shifted/10 text-delta-shifted",
    icon: ArrowUpDown,
  },
  inserted: {
    key: "delta.inserted",
    cls: "border-delta-inserted/25 bg-delta-inserted/10 text-delta-inserted",
    icon: PlusCircle,
  },
  modified: {
    key: "delta.modified",
    cls: "border-delta-inserted/25 bg-delta-inserted/10 text-delta-inserted",
    icon: PlusCircle,
  },
  added: {
    key: "delta.added",
    cls: "border-delta-inserted/25 bg-delta-inserted/10 text-delta-inserted",
    icon: PlusCircle,
  },
  expired: {
    key: "delta.expired",
    cls: "border-delta-expired/25 bg-delta-expired/10 text-delta-expired",
    icon: Archive,
  },
  removed: {
    key: "delta.removed",
    cls: "border-delta-danger/25 bg-delta-danger/10 text-delta-danger",
    icon: Archive,
  },
};

export function DeltaBadge({
  state,
  compact = false,
}: {
  state: DeltaState;
  compact?: boolean;
}) {
  const { t } = useI18n();
  const cfg = DELTA_STYLES[state];
  const Icon = cfg.icon;
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[11px] font-medium border tracking-tight",
        cfg.cls,
      )}
    >
      <Icon className="h-3 w-3 shrink-0" />
      {!compact && <span>{t(cfg.key)}</span>}
    </span>
  );
}

/* ---------------- Radix Dialog ---------------- */

export const Dialog = DialogPrimitive.Root;
export const DialogTrigger = DialogPrimitive.Trigger;

export function DialogContent({
  className,
  children,
  showCloseButton = true,
  ...props
}: React.ComponentPropsWithoutRef<typeof DialogPrimitive.Content> & { showCloseButton?: boolean }) {
  return (
    <DialogPrimitive.Portal>
      <DialogPrimitive.Overlay className="dialog-overlay-anim fixed inset-0 z-50 bg-black/45 backdrop-blur-[2px]" />
      <DialogPrimitive.Content
        className={cn(
          "dialog-content-anim fixed left-1/2 top-1/2 z-50 w-[calc(100vw-1.5rem)] sm:w-[calc(100vw-2rem)] max-w-xl max-h-[88dvh] overflow-y-auto -translate-x-1/2 -translate-y-1/2 rounded-xl border border-hairline-strong bg-elevated p-4 sm:p-5 shadow-2xl focus:outline-none",
          className,
        )}
        {...props}
      >
        {children}
        {showCloseButton && (
          <DialogPrimitive.Close
            aria-label="Close"
            className="absolute right-3 top-3 sm:right-3.5 sm:top-3.5 rounded-md p-1.5 text-fg-muted hover:bg-muted hover:text-fg transition-colors cursor-pointer"
          >
            <X className="h-4 w-4" />
          </DialogPrimitive.Close>
        )}
      </DialogPrimitive.Content>
    </DialogPrimitive.Portal>
  );
}

export function ConfirmDialog({
  open,
  onOpenChange,
  title,
  description,
  preview,
  confirmLabel,
  cancelLabel,
  pending = false,
  variant = "danger",
  onConfirm,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: string;
  description: string;
  preview?: string;
  confirmLabel: string;
  cancelLabel: string;
  pending?: boolean;
  variant?: "danger" | "primary";
  onConfirm: () => void;
}) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-sm rounded-2xl">
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
          <DialogDescription>{description}</DialogDescription>
        </DialogHeader>
        {preview && (
          <div className="mb-4 rounded-lg border border-hairline bg-sidebar/60 px-3 py-2 text-xs text-fg-secondary line-clamp-6">
            <DialogMarkdown text={preview} />
          </div>
        )}
        <div className="flex justify-end gap-2">
          <Button
            type="button"
            variant="ghost"
            size="sm"
            disabled={pending}
            onClick={() => onOpenChange(false)}
          >
            {cancelLabel}
          </Button>
          <Button
            type="button"
            variant={variant}
            size="sm"
            disabled={pending}
            onClick={onConfirm}
          >
            {pending && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
            {confirmLabel}
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}

export function DialogHeader({ className, ...props }: React.HTMLAttributes<HTMLDivElement>) {
  return <div className={cn("mb-4 space-y-1", className)} {...props} />;
}

export const DialogTitle = React.forwardRef<
  React.ElementRef<typeof DialogPrimitive.Title>,
  React.ComponentPropsWithoutRef<typeof DialogPrimitive.Title>
>(({ className, ...props }, ref) => (
  <DialogPrimitive.Title
    ref={ref}
    className={cn("text-[15px] font-semibold text-fg", className)}
    {...props}
  />
));
DialogTitle.displayName = "DialogTitle";

export const DialogDescription = React.forwardRef<
  React.ElementRef<typeof DialogPrimitive.Description>,
  React.ComponentPropsWithoutRef<typeof DialogPrimitive.Description>
>(({ className, children, ...props }, ref) => {
  if (typeof children === "string" && looksLikeMarkdown(children)) {
    return (
      <DialogPrimitive.Description ref={ref} asChild {...props}>
        <div className={cn("text-xs text-fg-muted", className)}>
          <DialogMarkdown text={children} />
        </div>
      </DialogPrimitive.Description>
    );
  }
  return (
    <DialogPrimitive.Description
      ref={ref}
      className={cn("text-xs text-fg-muted", className)}
      {...props}
    >
      {children}
    </DialogPrimitive.Description>
  );
});
DialogDescription.displayName = "DialogDescription";

/* ---------------- Radix Tabs ---------------- */

export const Tabs = TabsPrimitive.Root;

export const TabsList = React.forwardRef<
  React.ElementRef<typeof TabsPrimitive.List>,
  React.ComponentPropsWithoutRef<typeof TabsPrimitive.List>
>(({ className, ...props }, ref) => (
  <TabsPrimitive.List
    ref={ref}
    className={cn(
      "inline-flex items-center rounded-md border border-hairline bg-sidebar p-0.5 text-fg-muted",
      className,
    )}
    {...props}
  />
));
TabsList.displayName = "TabsList";

export const TabsTrigger = React.forwardRef<
  React.ElementRef<typeof TabsPrimitive.Trigger>,
  React.ComponentPropsWithoutRef<typeof TabsPrimitive.Trigger>
>(({ className, ...props }, ref) => (
  <TabsPrimitive.Trigger
    ref={ref}
    className={cn(
      "inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-[5px] px-2.5 py-1 text-xs font-medium transition-colors cursor-pointer data-[state=active]:bg-card data-[state=active]:text-fg data-[state=active]:shadow-xs",
      className,
    )}
    {...props}
  />
));
TabsTrigger.displayName = "TabsTrigger";

export const TabsContent = TabsPrimitive.Content;

/* ---------------- Smooth Collapsible (CSS Grid 0fr <-> 1fr) ---------------- */

export function Collapsible({
  open,
  children,
  className,
  innerClassName,
}: {
  open: boolean;
  children: React.ReactNode;
  className?: string;
  innerClassName?: string;
}) {
  return (
    <div
      aria-hidden={!open}
      className={cn(
        "grid transition-[grid-template-rows,opacity] duration-200 ease-out",
        open ? "grid-rows-[1fr] opacity-100" : "grid-rows-[0fr] opacity-0 pointer-events-none",
        className,
      )}
    >
      <div className={cn("overflow-hidden min-h-0", innerClassName)}>
        {children}
      </div>
    </div>
  );
}
