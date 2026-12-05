import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Trash2 } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";
import { api } from "@/api/client";
import { Button, ConfirmDialog } from "@/components/ui/primitives";
import { useI18n } from "@/i18n";

export function ClearKnowledgeBase({ collection }: { collection: string }) {
  const { t } = useI18n();
  const queryClient = useQueryClient();
  const [target, setTarget] = useState<string | null>(null);
  const clear = useMutation({
    mutationFn: api.clearCollection,
    onSuccess: async (_, clearedCollection) => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["collections"] }),
        queryClient.invalidateQueries({ queryKey: ["system-health"] }),
        queryClient.invalidateQueries({ queryKey: ["system-settings"] }),
        ...["documents", "commits", "browse-tree", "tree-diff", "versions"].map((key) =>
          queryClient.invalidateQueries({ queryKey: [key, clearedCollection] }),
        ),
      ]);
      setTarget(null);
      toast.success(t("settings.clearKnowledgeBaseDone", { collection: clearedCollection }));
    },
    onError: (error: Error) => toast.error(error.message),
  });

  return (
    <>
      <Button
        type="button"
        variant="danger"
        size="sm"
        disabled={!collection || clear.isPending}
        onClick={() => setTarget(collection)}
      >
        <Trash2 className="h-3.5 w-3.5" />
        {t("settings.clearKnowledgeBase")}
      </Button>
      <ConfirmDialog
        open={Boolean(target)}
        onOpenChange={(open) => {
          if (!open && !clear.isPending) setTarget(null);
        }}
        title={t("settings.clearKnowledgeBase")}
        description={t("settings.clearKnowledgeBaseWarning", { collection: target ?? "" })}
        confirmLabel={t("settings.clearKnowledgeBaseConfirm")}
        cancelLabel={t("shell.cancel")}
        pending={clear.isPending}
        onConfirm={() => {
          if (target) clear.mutate(target);
        }}
      />
    </>
  );
}
