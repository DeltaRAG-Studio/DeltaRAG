import { useEffect, useState } from "react";
import { ArrowLeft, ChevronRight } from "lucide-react";
import { Button } from "@/components/ui/primitives";
import { SettingsSkeleton } from "@/components/ui/Skeleton";
import { ConnectorNotice } from "./ConnectorNotice";
import { mergeBrowsePage, selectable } from "./contract";
import type { ConnectorText } from "./copy";
import { useConnectorBrowse } from "./queries";
import type { BrowseItem, ConnectorScope, ImportSelection } from "./types";

export function ConnectorBrowser({
  scope, tenantId, connectorId, collection, selected, disabled, text, onToggle,
}: {
  scope: ConnectorScope;
  tenantId: string;
  connectorId: string;
  collection: string;
  selected: ImportSelection[];
  disabled?: boolean;
  text: ConnectorText;
  onToggle: (item: BrowseItem) => void;
}) {
  const [cursor, setCursor] = useState<string | null>(null);
  const [items, setItems] = useState<BrowseItem[]>([]);
  const [path, setPath] = useState<BrowseItem[]>([]);
  const currentFolder = path.at(-1);
  const page = useConnectorBrowse(scope, tenantId, connectorId, cursor, collection, !disabled, currentFolder?.id);

  const navigateTo = (next: BrowseItem[]) => {
    setPath(next);
    setCursor(null);
    setItems([]);
  };

  useEffect(() => {
    setCursor(null);
    setItems([]);
    setPath([]);
  }, [connectorId, scope, tenantId, collection]);

  useEffect(() => {
    const data = page.data;
    if (!data || data.connector_id !== connectorId || data.cursor !== (cursor ?? "")) return;
    setItems((current) => mergeBrowsePage(current, data.items, Boolean(data.cursor)));
  }, [page.data, connectorId, cursor]);

  return (
    <div className="space-y-2" data-testid="connector-browser">
      {currentFolder && (
        <div className="flex items-center gap-2 text-xs text-fg-secondary">
          <Button type="button" variant="ghost" size="sm" aria-label={text("previousFolder")} onClick={() => navigateTo(path.slice(0, -1))}>
            <ArrowLeft className="h-3.5 w-3.5" />
          </Button>
          <span className="truncate">{path.map((item) => item.name).join(" / ")}</span>
        </div>
      )}
      {page.isLoading && items.length === 0 ? <SettingsSkeleton sections={1} /> : null}
      {page.isError ? (
        <ConnectorNotice tone="danger" message={page.error.message || text("loadError")} action={text("retry")} onAction={() => void page.refetch()} />
      ) : null}
      {!page.isLoading && !page.isError && items.length === 0 ? <ConnectorNotice message={text("browseEmpty")} /> : null}
      <ul className="space-y-1">
        {items.map((item) => {
          const picked = selected.some((entry) => entry.remote_id === item.id);
          return (
            <li key={item.id} className="flex items-center gap-2 rounded-lg border border-hairline px-2.5 py-1.5">
              <input type="checkbox" checked={picked} disabled={disabled || !selectable(item)} aria-label={item.name} onChange={() => onToggle(item)} />
              {item.kind === "file" ? <span className="min-w-0 flex-1 truncate text-xs text-fg">{item.name}</span> : (
                <button type="button" className="flex min-w-0 flex-1 items-center gap-1 text-left text-xs text-fg hover:underline" onClick={() => navigateTo([...path, item])}>
                  <span className="truncate">{item.name}</span><ChevronRight className="h-3.5 w-3.5 shrink-0" />
                </button>
              )}
              <span className="text-[10px] text-fg-muted">{item.kind === "folder" ? text("folder") : text("file")}</span>
              {picked && item.kind === "folder" ? <span className="text-[10px] text-fg-secondary">{text("recursive")}</span> : null}
            </li>
          );
        })}
      </ul>
      {page.data?.next_cursor ? (
        <Button type="button" size="sm" variant="secondary" disabled={page.isFetching} onClick={() => setCursor(page.data?.next_cursor ?? null)}>
          {text("loadMore")}
        </Button>
      ) : null}
    </div>
  );
}
