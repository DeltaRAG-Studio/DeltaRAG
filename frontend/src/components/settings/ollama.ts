import type { RoleDraft, RoleKey } from "./types";

export function ollamaRoleDefaults(role: RoleKey): Partial<RoleDraft> {
  const base = {
    base_url: "http://127.0.0.1:11434",
    api_key: "",
    clear_api_key: false,
    supports_vision: false,
  };
  return role === "embedding"
    ? { ...base, model: "all-minilm", dimensions: 384 }
    : { ...base, model: "", default_model: "", extra_models: [] };
}
