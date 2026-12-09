export type ConnectorScope = "platform" | "workspace" | "personal";

export type SecretMode = "keep" | "replace" | "clear";

export type ProviderField = {
  key: string;
  label: string;
  kind: "text" | "boolean" | "secret";
  required?: boolean;
};

export type ConnectorProvider = {
  id: string;
  label: string;
  maturity: "ga" | "beta";
  siteUrl?: string;
  fields: ProviderField[];
};

export type ConnectorRecord = {
  id: string;
  name: string;
  provider: string;
  enabled: boolean;
  version: number;
  has_credentials: boolean;
  config: Record<string, string | boolean>;
  scope_type?: ConnectorScope;
  status?: string;
  last_error?: string;
};

export type ConnectorCreate = {
  name: string;
  provider: string;
  enabled: boolean;
  config: Record<string, string | boolean>;
  clear_credentials: boolean;
  credentials?: Record<string, string>;
};

export type ConnectorPatch = {
  name: string;
  enabled: boolean;
  config: Record<string, string | boolean>;
  clear_credentials: boolean;
  credentials?: Record<string, string>;
};

export type BrowseItem = {
  id: string;
  name: string;
  kind: "file" | "folder" | "page";
};

export type BrowsePage = {
  cursor: string;
  connector_id: string;
  items: BrowseItem[];
  next_cursor: string | null;
};

export type ImportSelection = {
  remote_id: string;
  kind: "file" | "folder";
  name: string;
};

export type ImportCreate = {
  scope_type?: ConnectorScope;
  resource_id: string;
  acknowledge_reader_access: true;
  watch: boolean;
  selections: { remote_id: string; kind: "file" | "folder" }[];
};

export type ImportJob = {
  job_id: string;
  status: string;
  summary: { discovered: number; failed: number };
  failures: { remote_id: string; error: string }[];
};
