import type { ConnectorProvider, ConnectorRecord, ProviderField, SecretMode } from "./types";

export type ConnectorDraft = {
  id?: string;
  version: number;
  name: string;
  provider: string;
  enabled: boolean;
  config: Record<string, string | boolean>;
  credentialMode: SecretMode;
  credentialValues: Record<string, string>;
  hasCredentials: boolean;
};

export function emptyDraft(): ConnectorDraft {
  return {
    version: 0, name: "", provider: "", enabled: true, config: {},
    credentialMode: "replace", credentialValues: {}, hasCredentials: false,
  };
}

export function fieldsFor(providers: ConnectorProvider[], providerId: string): ProviderField[] {
  return providers.find((item) => item.id === providerId)?.fields ?? [];
}

export function draftFrom(record: ConnectorRecord, fields: ProviderField[]): ConnectorDraft {
  const mode: SecretMode = fields.some((field) => field.kind === "secret") && record.has_credentials ? "keep" : "replace";
  return {
    id: record.id,
    version: record.version,
    name: record.name,
    provider: record.provider,
    enabled: record.enabled,
    config: { ...record.config },
    credentialMode: mode,
    credentialValues: {},
    hasCredentials: record.has_credentials,
  };
}

export function withProvider(prev: ConnectorDraft, provider: string): ConnectorDraft {
  return { ...emptyDraft(), name: prev.name, provider, enabled: prev.enabled };
}

export function withCredentialMode(prev: ConnectorDraft, mode: SecretMode): ConnectorDraft {
  return { ...prev, credentialMode: mode, credentialValues: mode === "replace" ? prev.credentialValues : {} };
}
