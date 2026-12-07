import { createServer, type IncomingMessage, type ServerResponse } from "node:http";
import type { AddressInfo } from "node:net";
import type { TenantView, UserView } from "@/api/types";

export type SimActor = "admin" | "member" | "anonymous";

let actor: SimActor = "admin";
let tenants: TenantView[] = [];
let users: UserView[] = [];
let seq = 1;

export function setSimActor(next: SimActor) {
  actor = next;
}

export function resetSimDirectory() {
  seq = 1;
  actor = "admin";
  tenants = [
    {
      tenant_id: "default",
      name: "Acme Core",
      slug: "default",
      plan: "personal",
      created_at: "2026-01-01T00:00:00Z",
      member_count: 2,
      collection_count: 1,
    },
  ];
  users = [
    {
      user_id: "usr_admin",
      email: "alice@deltarag.dev",
      username: "Alice Admin",
      role: "admin",
      tenant_id: "default",
      tenant_ids: ["default"],
      avatar_color: "#18181b",
      is_active: true,
      permissions: [],
      created_at: "2026-01-01T00:00:00Z",
    },
  ];
}

function slugify(name: string) {
  return name.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "") || "tenant";
}

function send(res: ServerResponse, status: number, body: unknown) {
  res.writeHead(status, { "content-type": "application/json" });
  res.end(JSON.stringify(body));
}

async function readJson(req: IncomingMessage): Promise<Record<string, unknown>> {
  const chunks: Buffer[] = [];
  for await (const chunk of req) chunks.push(Buffer.from(chunk));
  if (chunks.length === 0) return {};
  return JSON.parse(Buffer.concat(chunks).toString("utf8")) as Record<string, unknown>;
}

function guardWrite(res: ServerResponse): boolean {
  if (actor === "admin") return true;
  send(res, actor === "anonymous" ? 401 : 403, {
    detail: actor === "anonymous" ? "Authentication required." : "Admin only.",
  });
  return false;
}

async function handle(req: IncomingMessage, res: ServerResponse) {
  const url = new URL(req.url || "/", "http://127.0.0.1");
  const path = url.pathname;
  const method = req.method || "GET";
  if (method === "GET" && path === "/api/v1/tenants") {
    send(res, 200, tenants);
    return;
  }
  if (method === "POST" && path === "/api/v1/tenants") {
    if (!guardWrite(res)) return;
    const body = await readJson(req);
    const name = String(body.name || "").trim();
    const plan = (body.plan as TenantView["plan"]) || "team";
    const tenant: TenantView = {
      tenant_id: `tn_${seq++}`,
      name,
      slug: slugify(name),
      plan,
      created_at: new Date().toISOString(),
      member_count: 1,
      collection_count: 0,
    };
    tenants.push(tenant);
    send(res, 200, tenant);
    return;
  }
  const tenantMatch = path.match(/^\/api\/v1\/tenants\/([^/]+)$/);
  if (tenantMatch && method === "PATCH") {
    if (!guardWrite(res)) return;
    const body = await readJson(req);
    const tenant = tenants.find((item) => item.tenant_id === decodeURIComponent(tenantMatch[1]));
    if (!tenant) {
      send(res, 404, { detail: "missing" });
      return;
    }
    if (typeof body.name === "string") tenant.name = body.name.trim();
    if (typeof body.plan === "string") tenant.plan = body.plan as TenantView["plan"];
    send(res, 200, tenant);
    return;
  }
  if (tenantMatch && method === "DELETE") {
    if (!guardWrite(res)) return;
    const tenantId = decodeURIComponent(tenantMatch[1]);
    if (tenantId === "default") {
      send(res, 400, { detail: "default tenant cannot be deleted" });
      return;
    }
    const tenant = tenants.find((item) => item.tenant_id === tenantId);
    tenants = tenants.filter((item) => item.tenant_id !== tenantId);
    send(res, 200, { deleted: tenantId, name: tenant?.name ?? tenantId });
    return;
  }
  if (method === "GET" && path === "/api/v1/admin/users") {
    if (!guardWrite(res)) return;
    send(res, 200, users);
    return;
  }
  if (method === "POST" && path === "/api/v1/admin/users") {
    if (!guardWrite(res)) return;
    const body = await readJson(req);
    const created: UserView = {
      user_id: `usr_${seq++}`,
      email: String(body.email || ""),
      username: String(body.username || ""),
      role: (body.role as UserView["role"]) || "member",
      tenant_id: "default",
      tenant_ids: Array.isArray(body.tenant_ids) ? (body.tenant_ids as string[]) : ["default"],
      avatar_color: "#0f766e",
      is_active: true,
      permissions: [],
      created_at: new Date().toISOString(),
    };
    users.push(created);
    send(res, 200, created);
    return;
  }
  send(res, 404, { detail: "not found" });
}

export async function withSimDirectory(run: () => Promise<void>) {
  resetSimDirectory();
  const server = createServer((req, res) => {
    handle(req, res).catch((err: unknown) => {
      send(res, 500, { detail: err instanceof Error ? err.message : String(err) });
    });
  });
  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", () => resolve()));
  const port = (server.address() as AddressInfo).port;
  const original = globalThis.fetch;
  globalThis.fetch = ((input: RequestInfo | URL, init?: RequestInit) => {
    const raw = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
    const path = raw.startsWith("http") ? `${new URL(raw).pathname}${new URL(raw).search}` : raw;
    return original(`http://127.0.0.1:${port}${path}`, init);
  }) as typeof fetch;
  try {
    await run();
  } finally {
    globalThis.fetch = original;
    await new Promise<void>((resolve, reject) => {
      server.close((err) => (err ? reject(err) : resolve()));
    });
  }
}
