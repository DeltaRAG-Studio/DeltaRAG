import type { ConnectorScope } from "./types";

export function connectorListKey(scope: ConnectorScope, tenantId: string) {
  return ["connectors", scope, tenantId] as const;
}

export function connectorProviderKey() {
  return ["connector-providers"] as const;
}

export function connectorImportableKey(tenantId: string) {
  return ["connector-importable", tenantId] as const;
}

export function connectorBrowseKey(
  scope: ConnectorScope,
  tenantId: string,
  connectorId: string,
  cursor: string,
  collection: string,
) {
  return ["connector-browse", scope, tenantId, connectorId, cursor, collection] as const;
}

export function connectorImportKey(tenantId: string, collection: string, jobId: string) {
  return ["connector-import", tenantId, collection, jobId] as const;
}
