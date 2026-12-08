import type { MessageKey } from "@/i18n";

export type AccessStatus = "active" | "disabled" | "banned";

export function accessStatusKey(status: AccessStatus): MessageKey {
  if (status === "disabled") return "access.status.disabled";
  if (status === "banned") return "access.status.banned";
  return "access.status.active";
}

export interface AccessBlock {
  code: "access_blocked";
  scope: "user" | "workspace";
  status: "disabled" | "banned";
  reason: string;
  message: string;
  appeal_email?: string;
  recovery_tenant_ids: string[];
  tenant_id?: string;
}

function oneEmail(value: unknown): string | undefined {
  if (typeof value !== "string") return undefined;
  const email = value.trim().toLowerCase();
  if (!/^[^\s@]+@[^\s@]+$/.test(email)) return undefined;
  return email;
}

export function readAccessBlock(value: unknown): AccessBlock | null {
  if (!value || typeof value !== "object") return null;
  const rec = value as Record<string, unknown>;
  if (rec.code !== "access_blocked") return null;
  if (rec.scope !== "user" && rec.scope !== "workspace") return null;
  if (rec.status !== "disabled" && rec.status !== "banned") return null;
  const recovery = Array.isArray(rec.recovery_tenant_ids)
    ? rec.recovery_tenant_ids.filter((item): item is string => typeof item === "string")
    : [];
  return {
    code: "access_blocked",
    scope: rec.scope,
    status: rec.status,
    reason: typeof rec.reason === "string" ? rec.reason : "",
    message: typeof rec.message === "string" ? rec.message : "",
    appeal_email: oneEmail(rec.appeal_email),
    recovery_tenant_ids: rec.scope === "workspace" ? recovery : [],
    tenant_id: typeof rec.tenant_id === "string" ? rec.tenant_id : undefined,
  };
}
