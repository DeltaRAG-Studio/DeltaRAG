import { ApiError } from "@/api/client";
import {
  ConnectorDemoBlocked,
  asBrowsePage,
  asImportJob,
  asProviderList,
  asRecordList,
  assertImportAllowed,
  connectorCollectionPath,
  connectorItemPath,
  ifMatch,
} from "@/components/connectors/contract";
import type {
  BrowsePage,
  ConnectorCreate,
  ConnectorPatch,
  ConnectorRecord,
  ConnectorScope,
  ImportCreate,
  ImportJob,
} from "@/components/connectors/types";
import { useAuthStore } from "@/stores/authStore";

let refreshing = false;

function onUnauthorized() {
  if (refreshing) return;
  refreshing = true;
  void useAuthStore.getState().refresh().finally(() => {
    refreshing = false;
  });
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, {
    ...init,
    credentials: "same-origin",
    headers: { Accept: "application/json", ...(init?.headers ?? {}) },
  });
  if (res.status === 204 || res.status === 205) return undefined as T;
  const raw = await res.text();
  let data: unknown;
  if (raw) {
    try {
      data = JSON.parse(raw) as unknown;
    } catch {
      if (!res.ok) throw new ApiError(res.status, raw.slice(0, 180) || `HTTP ${res.status}`);
      throw new Error("Connector response was not JSON.");
    }
  }
  if (!res.ok) {
    if (res.status === 401) onUnauthorized();
    const detail = data && typeof data === "object" && "detail" in data ? (data as { detail?: unknown }).detail : undefined;
    throw new ApiError(res.status, typeof detail === "string" && detail ? detail : `HTTP ${res.status}`);
  }
  return data as T;
}

function matchHeader(version: number | undefined): Record<string, string> | Promise<never> {
  if (version === undefined) return {};
  try {
    return { "If-Match": ifMatch(version) };
  } catch (error) {
    return Promise.reject(error instanceof Error ? error : new Error("If-Match is required."));
  }
}

function send<T>(path: string, method: string, body: unknown, demoMode: boolean, version?: number): Promise<T> {
  if (demoMode) return Promise.reject(new ConnectorDemoBlocked());
  const match = matchHeader(version);
  if (match instanceof Promise) return match;
  return request<T>(path, {
    method,
    headers: { "Content-Type": "application/json", ...match },
    body: JSON.stringify(body),
  });
}

export function listConnectors(scope: ConnectorScope, tenantId: string) {
  return request<unknown>(connectorCollectionPath(scope, tenantId)).then(asRecordList);
}

export function listConnectorProviders() {
  return request<unknown>("/api/v1/connectors/providers").then(asProviderList);
}

export function listImportable(tenantId: string) {
  return request<unknown>(`/api/v1/workspaces/${encodeURIComponent(tenantId)}/connectors/importable`).then(asRecordList);
}

export function createConnector(scope: ConnectorScope, tenantId: string, body: ConnectorCreate, demoMode = false) {
  return send<unknown>(connectorCollectionPath(scope, tenantId), "POST", body, demoMode).then((data) => asRecordList([data])[0] as ConnectorRecord);
}

export function updateConnector(scope: ConnectorScope, tenantId: string, id: string, version: number, body: ConnectorPatch, demoMode = false) {
  return send<unknown>(connectorItemPath(scope, tenantId, id), "PATCH", body, demoMode, version).then((data) => asRecordList([data])[0] as ConnectorRecord);
}

export function deleteConnector(scope: ConnectorScope, tenantId: string, id: string, version: number, demoMode = false) {
  if (demoMode) return Promise.reject(new ConnectorDemoBlocked());
  const match = matchHeader(version);
  if (match instanceof Promise) return match;
  return request<unknown>(connectorItemPath(scope, tenantId, id), { method: "DELETE", headers: match });
}

export function browseConnector(
  scope: ConnectorScope,
  tenantId: string,
  connectorId: string,
  cursor: string | null,
  collection: string,
  demoMode = false,
  parentId: string | null = null,
): Promise<BrowsePage> {
  if (demoMode) return Promise.reject(new ConnectorDemoBlocked());
  const body = { collection, ...(cursor && { cursor }), ...(parentId && { parent_id: parentId }) };
  return request<unknown>(connectorItemPath(scope, tenantId, connectorId, "/browse"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  }).then((data) => asBrowsePage(data, cursor ?? "", connectorId));
}

export function createImport(collection: string, body: ImportCreate, demoMode = false) {
  try {
    assertImportAllowed(body, demoMode);
  } catch (error) {
    return Promise.reject(error);
  }
  const path = `/api/v1/collections/${encodeURIComponent(collection)}/connector-imports`;
  return send<unknown>(path, "POST", body, demoMode).then(asImportJob);
}

export function getImport(collection: string, jobId: string): Promise<ImportJob> {
  const path = `/api/v1/collections/${encodeURIComponent(collection)}/connector-imports/${encodeURIComponent(jobId)}`;
  return request<unknown>(path).then(asImportJob);
}
