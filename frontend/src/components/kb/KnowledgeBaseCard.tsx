import { Cpu, Images, Library, Settings2, Trash2 } from "lucide-react";
import type { CollectionInfo } from "@/api/types";
import { Badge, Button } from "@/components/ui/primitives";
import { useI18n } from "@/i18n";
import { KnowledgeBaseAvatar } from "./KnowledgeBaseAvatar";

export function KnowledgeBaseCard({ col, canEdit, onOpen, onManage, onDelete }: {
  col: CollectionInfo;
  canEdit: boolean;
  onOpen: () => void;
  onManage: () => void;
  onDelete: () => void;
}) {
  const { t } = useI18n();
  return (
    <li>
      <div className="flex h-full flex-col rounded-2xl border border-hairline bg-card p-4 transition-colors hover:border-hairline-strong">
        <button
          type="button"
          onClick={onOpen}
          className="flex min-w-0 flex-1 cursor-pointer flex-col items-start gap-2 text-left"
        >
          <span className="flex w-full items-center gap-2">
            <Library className="h-4 w-4 shrink-0 text-fg-muted" />
            <span className="truncate text-sm font-semibold text-fg">{col.name}</span>
          </span>
          <span className="line-clamp-2 min-h-10 text-xs text-fg-secondary">
            {col.description || "—"}
          </span>
          <span className="text-[11px] text-fg-muted">
            {t("kb.docs", { count: col.document_count })}
            {" · "}
            {t("kb.chunks", { count: col.active_chunks })}
          </span>
          <span className="flex flex-wrap items-center gap-1.5">
            <Badge className="max-w-full font-mono text-[10px]">
              <Cpu className="mr-1 h-2.5 w-2.5" />
              <span className="truncate">
                {col.embed_model} · {col.embedding_dim}d
              </span>
            </Badge>
            {col.rerank_model && (
              <Badge className="max-w-full font-mono text-[10px] text-fg-muted">
                <span className="truncate">rerank: {col.rerank_model}</span>
              </Badge>
            )}
            {col.requires_vision && (
              <Badge className="border-delta-inserted/30 bg-delta-inserted/10 text-[10px] text-delta-inserted">
                <Images className="mr-1 h-2.5 w-2.5" />
                {t("kb.multimodalShort")}
              </Badge>
            )}
            {col.has_vectors && (
              <Badge className="text-[10px] text-fg-muted">{t("kb.modelsSealed")}</Badge>
            )}
          </span>
          <span className="mt-1 flex items-center gap-1.5 text-[11px] text-fg-secondary">
            <span className="flex items-center">
              <KnowledgeBaseAvatar
                name={col.creator_username || "?"}
                url={col.creator_avatar_url}
                color={col.creator_avatar_color}
                className="relative z-10"
              />
              {(col.contributors ?? []).length > 0 && (
                <span className="ml-1 flex items-center">
                  {(col.contributors ?? []).map((person, index) => (
                    <KnowledgeBaseAvatar
                      key={person.user_id}
                      name={person.username || "?"}
                      url={person.avatar_url}
                      color={person.avatar_color}
                      className="-ml-1.5 ring-2 ring-card"
                      style={{ zIndex: 8 - index }}
                      title={person.username}
                    />
                  ))}
                </span>
              )}
            </span>
            <span className="truncate">
              {col.creator_username || t("kb.creatorUnknown")}
            </span>
          </span>
        </button>
        {(canEdit || col.can_manage_access) && (
          <div className="mt-3 flex flex-wrap items-center gap-2">
            <Button type="button" variant="secondary" size="sm" onClick={onManage}>
              <Settings2 className="h-3.5 w-3.5" />
              {t("kb.manage")}
            </Button>
            {canEdit && col.name !== "default" && (
              <Button type="button" variant="ghost" size="sm" onClick={onDelete}>
                <Trash2 className="h-3.5 w-3.5" />
                {t("chat.deleteMessage")}
              </Button>
            )}
          </div>
        )}
      </div>
    </li>
  );
}
