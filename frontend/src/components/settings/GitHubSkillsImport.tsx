import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Github, Loader2 } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";
import { api } from "@/api/client";
import { Button, Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle, Input } from "@/components/ui/primitives";
import { useI18n } from "@/i18n";

export function GitHubSkillsImport({ path, adminToken }: { path: string; adminToken?: string }) {
  const { locale } = useI18n();
  const zh = locale === "zh";
  const queryClient = useQueryClient();
  const [open, setOpen] = useState(false);
  const [repository, setRepository] = useState("");
  const [ref, setRef] = useState("");
  const [directory, setDirectory] = useState("");

  const mutation = useMutation({
    mutationFn: () => api.importGitHubSkills(path, { repository, ref, directory }, adminToken),
    onSuccess: async (items) => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["skills-list"] }),
        queryClient.invalidateQueries({ queryKey: ["chat-meta"] }),
      ]);
      toast.success(
        items.length
          ? (zh ? `已导入 ${items.length} 个 Skills` : `Imported ${items.length} Skills`)
          : (zh ? "这些 Skills 已导入" : "These Skills are already imported"),
      );
      setOpen(false);
      setRepository("");
      setRef("");
      setDirectory("");
    },
    onError: (error) => toast.error(error.message),
  });

  const title = zh ? "从 GitHub 导入" : "Import from GitHub";
  return (
    <Dialog open={open} onOpenChange={(next) => { if (!mutation.isPending) setOpen(next); }}>
      <Button variant="secondary" size="sm" onClick={() => setOpen(true)}>
        <Github className="h-3.5 w-3.5" />
        {title}
      </Button>
      <DialogContent className="max-w-md rounded-2xl">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <Github className="h-4 w-4 text-fg-muted" />
            {title}
          </DialogTitle>
          <DialogDescription>
            {zh ? "将公开仓库中的 SKILL.md 导入当前作用域。" : "Import SKILL.md files from a public repository into this scope."}
          </DialogDescription>
        </DialogHeader>
        <form
          className="space-y-3"
          onSubmit={(event) => {
            event.preventDefault();
            mutation.mutate();
          }}
        >
          <label className="block space-y-1.5">
            <span className="text-[11px] font-medium text-fg-secondary">
              {zh ? "公开仓库" : "Public repository"}
            </span>
            <Input
              required
              value={repository}
              onChange={(event) => setRepository(event.target.value)}
              placeholder="owner/repository"
            />
          </label>
          <label className="block space-y-1.5">
            <span className="text-[11px] font-medium text-fg-secondary">
              {zh ? "分支、标签或提交（可选）" : "Branch, tag, or commit (optional)"}
            </span>
            <Input
              value={ref}
              placeholder="main"
              onChange={(event) => setRef(event.target.value)}
            />
          </label>
          <label className="block space-y-1.5">
            <span className="text-[11px] font-medium text-fg-secondary">
              {zh ? "子目录（可选）" : "Subdirectory (optional)"}
            </span>
            <Input
              value={directory}
              onChange={(event) => setDirectory(event.target.value)}
              placeholder="skills"
            />
          </label>
          <div className="flex justify-end gap-2 pt-2">
            <Button
              type="button"
              variant="ghost"
              size="sm"
              disabled={mutation.isPending}
              onClick={() => setOpen(false)}
            >
              {zh ? "取消" : "Cancel"}
            </Button>
            <Button type="submit" variant="primary" size="sm" disabled={mutation.isPending || !repository.trim()}>
              {mutation.isPending && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
              {mutation.isPending ? (zh ? "正在导入…" : "Importing…") : (zh ? "导入" : "Import")}
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}
