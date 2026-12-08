import { Badge } from "@/components/ui/primitives";

export function connectorProviderOf(doc: object): string | null {
  const source = (doc as { source?: { kind?: unknown; issuer_label?: unknown } | null }).source;
  if (!source || typeof source !== "object" || source.kind !== "connector") return null;
  return typeof source.issuer_label === "string" && source.issuer_label.trim() ? source.issuer_label.trim() : null;
}

export function ConnectorProviderBadge({ doc }: { doc: object }) {
  const provider = connectorProviderOf(doc);
  if (!provider) return null;
  return (
    <Badge data-testid="connector-provider" className="shrink-0 text-[10px]">
      {provider}
    </Badge>
  );
}
