import type {
  BrowseItem,
  BrowsePage,
  ConnectorCreate,
  ConnectorPatch,
  ConnectorProvider,
  ConnectorRecord,
  ConnectorScope,
  ImportCreate,
  ImportJob,
  ImportSelection,
  ProviderField,
  SecretMode,
} from "./types";

const STORED_SECRET_KEYS = new Set([
  "secret", "secrets", "token", "refresh_token", "access_token", "api_key", "api_token",
  "password", "client_secret", "app_secret", "private_key", "credentials",
]);
const CREDENTIAL_KEYS = ["token", "refresh_token", "client_id", "client_secret", "app_id", "app_secret", "api_token"] as const;

export class ConnectorDemoBlocked extends Error {
  readonly code = "demo-readonly";
  constructor() {
    super("demo-readonly");
    this.name = "ConnectorDemoBlocked";
  }
}

export function connectorCollectionPath(scope: ConnectorScope, tenantId: string): string {
  if (scope === "platform") return "/api/v1/platform/connectors";
  if (scope === "workspace") return `/api/v1/workspaces/${encodeURIComponent(tenantId)}/connectors`;
  return `/api/v1/me/workspaces/${encodeURIComponent(tenantId)}/connectors`;
}

export function connectorItemPath(scope: ConnectorScope, tenantId: string, id: string, suffix = ""): string {
  return `${connectorCollectionPath(scope, tenantId)}/${encodeURIComponent(id)}${suffix}`;
}

export function ifMatch(version: number): string {
  if (!Number.isInteger(version) || version < 1) throw new Error("If-Match is required.");
  return `"${version}"`;
}

export function stripStoredSecrets<T>(value: T): T {
  if (Array.isArray(value)) return value.map((item) => stripStoredSecrets(item)) as T;
  if (!value || typeof value !== "object") return value;
  const out: Record<string, unknown> = {};
  for (const [key, child] of Object.entries(value as Record<string, unknown>)) {
    const stored = STORED_SECRET_KEYS.has(key) && (typeof child === "string" || (child !== null && typeof child === "object"));
    if (stored) continue;
    out[key] = stripStoredSecrets(child);
  }
  return out as T;
}

export function isForbiddenStatus(error: unknown): boolean {
  return Boolean(error && typeof error === "object" && (error as { status?: number }).status === 403);
}

export function asRecordList(data: unknown): ConnectorRecord[] {
  if (!Array.isArray(data)) throw new Error("Connector list must be a JSON array.");
  return data.map(normalizeRecord);
}

export function asProviderList(data: unknown): ConnectorProvider[] {
  const providers = data && typeof data === "object" ? (data as { providers?: unknown }).providers : undefined;
  if (!Array.isArray(providers)) throw new Error("Connector providers must be an object with providers.");
  return providers.map(normalizeProvider);
}

export function asBrowsePage(data: unknown, cursor: string, connectorId: string): BrowsePage {
  if (!data || typeof data !== "object" || !Array.isArray((data as { items?: unknown }).items)) {
    throw new Error("Connector browse response is missing items.");
  }
  const page = stripStoredSecrets(data) as { items: Record<string, unknown>[]; next_cursor?: unknown };
  return {
    cursor,
    connector_id: connectorId,
    items: page.items.map(normalizeItem),
    next_cursor: typeof page.next_cursor === "string" && page.next_cursor ? page.next_cursor : null,
  };
}

export function asImportJob(data: unknown): ImportJob {
  if (!data || typeof data !== "object") throw new Error("Import job response is missing.");
  const job = stripStoredSecrets(data) as Partial<ImportJob> & { summary?: { discovered?: unknown; failed?: unknown }; failures?: unknown };
  if (!job.job_id || !job.status || !job.summary) throw new Error("Import job response is missing job_id or status.");
  const failures = Array.isArray(job.failures) ? job.failures : [];
  return {
    job_id: String(job.job_id),
    status: String(job.status),
    summary: {
      discovered: numberValue(job.summary.discovered),
      failed: numberValue(job.summary.failed),
    },
    failures: failures.map((item) => {
      const row = item as { remote_id?: unknown; error?: unknown };
      return { remote_id: String(row.remote_id ?? ""), error: String(row.error ?? "") };
    }),
  };
}

export function buildConnectorBody(input: {
  id?: string;
  name: string;
  provider: string;
  enabled: boolean;
  fields: ProviderField[];
  config: Record<string, string | boolean>;
  credentialMode: SecretMode;
  credentialValues: Record<string, string>;
  hasCredentials: boolean;
}): ConnectorCreate | ConnectorPatch {
  const config: Record<string, string | boolean> = {};
  for (const field of input.fields) {
    if (field.kind === "secret") continue;
    const value = input.config[field.key];
    if (field.kind === "boolean") {
      config[field.key] = Boolean(value);
      continue;
    }
    const text = String(value ?? "").trim();
    if (text || field.required) config[field.key] = text;
  }
  const credentials = input.credentialMode === "replace" ? credentialValues(input.credentialValues) : undefined;
  const body = {
    name: input.name.trim(),
    enabled: input.enabled,
    config,
    clear_credentials: input.credentialMode === "clear" && input.hasCredentials,
    ...(credentials ? { credentials } : {}),
  };
  return input.id ? body : { ...body, provider: input.provider };
}

export function missingConnectorField(input: {
  name: string;
  provider: string;
  fields: ProviderField[];
  config: Record<string, string | boolean>;
  credentialMode: SecretMode;
  credentialValues: Record<string, string>;
  hasCredentials: boolean;
}): string | null {
  if (!input.name.trim() || !input.provider) return "name";
  for (const field of input.fields) {
    if (field.kind === "secret" || field.kind === "boolean" || !field.required) continue;
    if (!String(input.config[field.key] ?? "").trim()) return field.key;
  }
  const replacing = input.credentialMode === "replace";
  const needsSecret = input.fields.some((field) => field.kind === "secret") && !input.hasCredentials && input.credentialMode === "keep";
  if ((replacing || needsSecret) && !credentialValues(input.credentialValues)) return "credentials";
  return null;
}

export function toggleSelection(current: ImportSelection[], item: BrowseItem): ImportSelection[] {
  if (!selectable(item)) return current;
  if (current.some((entry) => entry.remote_id === item.id)) return current.filter((entry) => entry.remote_id !== item.id);
  return [...current, { remote_id: item.id, kind: item.kind === "folder" ? "folder" : "file", name: item.name }];
}

export function mergeBrowsePage(current: BrowseItem[], page: BrowseItem[], append: boolean): BrowseItem[] {
  if (!append) return page;
  const seen = new Set(current.map((item) => item.id));
  return [...current, ...page.filter((item) => !seen.has(item.id))];
}

export function importInProgress(status: string): boolean {
  return status === "queued" || status === "running";
}

export function showConnectorImportTab(isVersionUpdate: boolean): boolean {
  return !isVersionUpdate;
}

export function canStartImport(input: { demoMode: boolean; resourceId: string; collectionId: string; count: number; acknowledged: boolean }): boolean {
  return Boolean(!input.demoMode && input.resourceId && input.collectionId && input.count > 0 && input.acknowledged);
}

export function assertImportAllowed(body: ImportCreate, demoMode: boolean): void {
  if (demoMode) throw new ConnectorDemoBlocked();
  if (body.acknowledge_reader_access !== true || !body.resource_id || body.selections.length === 0) {
    throw new Error("import target is incomplete");
  }
}

export function selectable(item: BrowseItem): boolean {
  return item.id.length > 0 && item.id.length <= 200 && !item.id.includes("://");
}

function credentialValues(values: Record<string, string>): Record<string, string> | undefined {
  const credentials: Record<string, string> = {};
  for (const key of CREDENTIAL_KEYS) {
    const value = (values[key] ?? "").trim();
    if (value) credentials[key] = value;
  }
  return Object.keys(credentials).length ? credentials : undefined;
}

function normalizeRecord(raw: unknown): ConnectorRecord {
  const clean = (raw && typeof raw === "object" ? stripStoredSecrets(raw) : {}) as Partial<ConnectorRecord>;
  const scope = clean.scope_type;
  return {
    id: String(clean.id ?? ""),
    name: String(clean.name ?? ""),
    provider: String(clean.provider ?? ""),
    enabled: Boolean(clean.enabled),
    version: Number.isInteger(clean.version) ? Number(clean.version) : 0,
    has_credentials: Boolean(clean.has_credentials),
    config: configMap(clean.config),
    ...(scope === "platform" || scope === "workspace" || scope === "personal" ? { scope_type: scope } : {}),
    ...(typeof clean.status === "string" && clean.status ? { status: clean.status } : {}),
    ...(typeof clean.last_error === "string" && clean.last_error ? { last_error: clean.last_error } : {}),
  };
}

function providerMaturity(id: string, raw: unknown): "ga" | "beta" {
  if (raw === "ga" || raw === "beta") return raw;
  return id === "github" ? "ga" : "beta";
}

function normalizeProvider(raw: unknown): ConnectorProvider {
  const clean = (raw && typeof raw === "object" ? stripStoredSecrets(raw) : {}) as {
    id?: unknown; label?: unknown; maturity?: unknown; site_url?: unknown; config_fields?: unknown; secret_fields?: unknown;
  };
  const configFields = Array.isArray(clean.config_fields) ? clean.config_fields : [];
  const secretFields = Array.isArray(clean.secret_fields) ? clean.secret_fields : [];
  const fields: ProviderField[] = [
    ...configFields.map((item) => {
      const field = item as { name?: unknown; type?: unknown; required?: unknown };
      return {
        key: String(field.name ?? ""),
        label: String(field.name ?? ""),
        kind: field.type === "boolean" ? "boolean" as const : "text" as const,
        required: Boolean(field.required),
      };
    }),
    ...secretFields.map((name) => ({ key: String(name), label: String(name), kind: "secret" as const })),
  ];
  const id = String(clean.id ?? "");
  return {
    id,
    label: String(clean.label ?? clean.id ?? ""),
    maturity: providerMaturity(id, clean.maturity),
    ...(typeof clean.site_url === "string" && clean.site_url ? { siteUrl: clean.site_url } : {}),
    fields: fields.filter((field) => field.key),
  };
}

function normalizeItem(raw: Record<string, unknown>): BrowseItem {
  const kind = raw.kind === "folder" || raw.kind === "page" ? raw.kind : "file";
  return { id: String(raw.item_id ?? ""), name: String(raw.name ?? ""), kind };
}

function configMap(value: unknown): Record<string, string | boolean> {
  if (!value || typeof value !== "object" || Array.isArray(value)) return {};
  return Object.fromEntries(Object.entries(value).filter((entry) => typeof entry[1] === "string" || typeof entry[1] === "boolean"));
}

function numberValue(value: unknown): number {
  return typeof value === "number" ? value : 0;
}
