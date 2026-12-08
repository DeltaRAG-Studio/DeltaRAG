import { useQuery } from "@tanstack/react-query";
import { browseConnector, getImport, listConnectorProviders, listConnectors, listImportable } from "@/api/connectorApi";
import { importInProgress } from "./contract";
import { connectorBrowseKey, connectorImportKey, connectorImportableKey, connectorListKey, connectorProviderKey } from "./keys";
import type { ConnectorScope } from "./types";

export function useConnectorList(scope: ConnectorScope, tenantId: string, active = true) {
  return useQuery({
    queryKey: connectorListKey(scope, tenantId),
    queryFn: () => listConnectors(scope, tenantId),
    enabled: active && Boolean(tenantId),
  });
}

export function useConnectorProviders(active = true) {
  return useQuery({
    queryKey: connectorProviderKey(),
    queryFn: () => listConnectorProviders(),
    enabled: active,
  });
}

export function useImportable(tenantId: string, active: boolean) {
  return useQuery({
    queryKey: connectorImportableKey(tenantId),
    queryFn: () => listImportable(tenantId),
    enabled: active && Boolean(tenantId),
  });
}

export function useConnectorBrowse(
  scope: ConnectorScope,
  tenantId: string,
  connectorId: string,
  cursor: string | null,
  collection: string,
  enabled: boolean,
  parentId: string | null = null,
) {
  return useQuery({
    queryKey: [...connectorBrowseKey(scope, tenantId, connectorId, cursor ?? "", collection), parentId],
    queryFn: () => browseConnector(scope, tenantId, connectorId, cursor, collection, false, parentId),
    enabled: enabled && Boolean(tenantId && connectorId && collection),
  });
}

export function useImportJob(tenantId: string, collection: string, jobId: string) {
  return useQuery({
    queryKey: connectorImportKey(tenantId, collection, jobId),
    queryFn: () => getImport(collection, jobId),
    enabled: Boolean(tenantId && collection && jobId),
    refetchInterval: (query) => (importInProgress(query.state.data?.status ?? "") ? 2000 : false),
  });
}
