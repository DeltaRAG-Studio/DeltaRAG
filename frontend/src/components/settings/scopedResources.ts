import type { ModelPurpose } from "@/api/types";

export type ResourceKind = "models" | "mcp" | "skills";
export type ResourceScope = "platform" | "workspace" | "personal";
export type Resource = {
  id: string;
  name: string;
  scope_type: ResourceScope;
  scope_id: string;
  version: number;
  enabled: boolean;
  model?: string;
  provider?: string;
  url?: string;
  transport?: string;
  status?: string;
  has_secret?: boolean;
};
export type ScopePolicy = {
  blocked_ids: string[];
  disabled_resources: ResourceKind[];
  allow_personal: boolean;
  mcp_hosts: string[];
  denied_tool_scopes: string[];
};
export type ScopeDefaults = Record<"chat" | ModelPurpose, string> & { mcp: string[]; skills: string[] };
export type EffectiveResources = Record<ResourceKind, Array<Pick<Resource, "id" | "name" | "scope_type"> & {
  effective_enabled: boolean;
}>> & { defaults: Partial<ScopeDefaults> };
export const emptyResource = { name: "", provider: "openai_compat", model: "", url: "", secret: "", clear_secret: false };
