import { afterEach, describe, expect, it, vi } from "vitest";
import {
  browseConnector,
  createConnector,
  createImport,
  deleteConnector,
  listConnectorProviders,
  listConnectors,
  updateConnector,
} from "@/api/connectorApi";
import { SUPPORTED_LOCALES } from "@/i18n";
import {
  asBrowsePage,
  asProviderList,
  asRecordList,
  buildConnectorBody,
  canStartImport,
  connectorCollectionPath,
  ifMatch,
  mergeBrowsePage,
  selectable,
  showConnectorImportTab,
  toggleSelection,
} from "./contract";
import { CONNECTOR_COPY, connectorText, type ConnectorCopyKey } from "./copy";
import { emptyDraft, withCredentialMode } from "./draft";
import { connectorBrowseKey, connectorImportKey, connectorListKey, connectorProviderKey } from "./keys";
import type { ImportCreate, ProviderField } from "./types";

const fields: ProviderField[] = [
  { key: "host", label: "host", kind: "text", required: true },
  { key: "allow_repo_root", label: "allow_repo_root", kind: "boolean" },
  { key: "notes", label: "notes", kind: "text" },
  { key: "token", label: "token", kind: "secret" },
];

const bodyInput = {
  name: "Drive",
  provider: "github",
  enabled: true,
  fields,
  config: { host: "acme/docs", allow_repo_root: false, notes: "  ", token: "do-not-copy" },
  credentialMode: "keep" as const,
  credentialValues: { token: "typed-token" },
  hasCredentials: true,
};

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("connector contract", () => {
  it("isolates cache keys and scope paths", () => {
    expect(connectorListKey("personal", "a")).not.toEqual(connectorListKey("personal", "b"));
    expect(connectorListKey("platform", "a")).not.toEqual(connectorListKey("workspace", "a"));
    expect(connectorProviderKey()).toEqual(["connector-providers"]);
    expect(connectorBrowseKey("personal", "a", "c", "n", "kb")[4]).toBe("n");
    expect(connectorImportKey("a", "kb", "job")[3]).toBe("job");
    expect(connectorCollectionPath("platform", "ignored")).toBe("/api/v1/platform/connectors");
    expect(connectorCollectionPath("workspace", "a/b")).toBe("/api/v1/workspaces/a%2Fb/connectors");
    expect(connectorCollectionPath("personal", "team 1")).toBe("/api/v1/me/workspaces/team%201/connectors");
    expect(ifMatch(2)).toBe('"2"');
    expect(() => ifMatch(0)).toThrow(/If-Match/);
  });

  it("reads public records and drops stored secrets", () => {
    const [record] = asRecordList([{
      id: "cn_1", name: "Drive", provider: "github", enabled: true, version: 3,
      has_credentials: true, secret: "leaked-value", token: "also-leaked",
      config: { host: "acme/docs", password: "hidden", allow_repo_root: false },
    }]);
    expect(record?.has_credentials).toBe(true);
    expect(record?.version).toBe(3);
    expect(record?.config).toEqual({ host: "acme/docs", allow_repo_root: false });
    expect(JSON.stringify(record)).not.toContain("leaked");
    expect(JSON.stringify(record)).not.toContain("hidden");
    expect(() => asRecordList({ items: [] })).toThrow(/JSON array/);
    expect(() => asProviderList([])).toThrow(/providers/);
    expect(asProviderList({
      providers: [{ id: "github", label: "GitHub", config_fields: [{ name: "host", type: "string", required: true }], secret_fields: ["token"] }],
    })[0]?.fields.map((field) => field.kind)).toEqual(["text", "secret"]);
    expect(() => asBrowsePage({ next_cursor: null }, "", "c")).toThrow(/items/);
  });

  it("keeps, replaces, or clears the credential set without copying it into config", () => {
    const kept = buildConnectorBody({ ...bodyInput, id: "cn_1" });
    expect(kept).not.toHaveProperty("provider");
    expect(kept.credentials).toBeUndefined();
    expect(kept.clear_credentials).toBe(false);
    expect(kept.config).toEqual({ host: "acme/docs", allow_repo_root: false });

    const replaced = buildConnectorBody({ ...bodyInput, credentialMode: "replace", hasCredentials: false });
    expect(replaced.credentials).toEqual({ token: "typed-token" });
    expect(replaced).toMatchObject({ provider: "github" });
    expect(JSON.stringify(replaced.config)).not.toContain("do-not-copy");

    const cleared = buildConnectorBody({ ...bodyInput, id: "cn_1", credentialMode: "clear", credentialValues: {} });
    expect(cleared.clear_credentials).toBe(true);
    expect(cleared.credentials).toBeUndefined();
    expect(JSON.stringify(cleared)).not.toContain("admin_publish_ack");
    expect(withCredentialMode({ ...emptyDraft(), credentialValues: { token: "typed-token" } }, "keep").credentialValues).toEqual({});
  });

  it("submits folders as folders and pages as files", () => {
    const folder = { id: "dir", name: "Specs", kind: "folder" as const };
    const page = { id: "page-1", name: "Home", kind: "page" as const };
    const selected = toggleSelection(toggleSelection([], folder), page);
    expect(selected).toEqual([
      { remote_id: "dir", kind: "folder", name: "Specs" },
      { remote_id: "page-1", kind: "file", name: "Home" },
    ]);
    expect(toggleSelection(selected, folder)).toHaveLength(1);
    expect(selectable({ id: "https://files.example/a", name: "A", kind: "file" })).toBe(false);
    expect(selectable({ id: "x".repeat(201), name: "A", kind: "file" })).toBe(false);
    expect(mergeBrowsePage(
      [{ id: "a", name: "A", kind: "file" }],
      [{ id: "a", name: "A", kind: "file" }, { id: "b", name: "B", kind: "folder" }],
      true,
    )).toHaveLength(2);
    expect(showConnectorImportTab(true)).toBe(false);
    expect(canStartImport({ demoMode: false, resourceId: "c", collectionId: "kb", count: 1, acknowledged: false })).toBe(false);
    expect(canStartImport({ demoMode: true, resourceId: "c", collectionId: "kb", count: 1, acknowledged: true })).toBe(false);
    expect(canStartImport({ demoMode: false, resourceId: "c", collectionId: "kb", count: 1, acknowledged: true })).toBe(true);
  });

  it("refuses demo writes and a missing version before fetch", async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    const created = buildConnectorBody({ ...bodyInput, credentialMode: "replace" });
    await expect(createConnector("personal", "t", { ...created, provider: "github" }, true)).rejects.toMatchObject({ code: "demo-readonly" });
    await expect(deleteConnector("workspace", "t", "cn_1", 1, true)).rejects.toMatchObject({ code: "demo-readonly" });
    await expect(updateConnector("workspace", "t", "cn_1", 0, created, false)).rejects.toThrow(/If-Match/);
    await expect(browseConnector("personal", "t", "cn_1", null, "kb", true)).rejects.toMatchObject({ code: "demo-readonly" });
    const imported: ImportCreate = { resource_id: "", acknowledge_reader_access: true, watch: false, selections: [] };
    await expect(createImport("kb", imported, false)).rejects.toThrow(/incomplete/);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("patches with If-Match and posts the import acknowledgement", async () => {
    const fetchMock = vi.fn(async (url: string) => {
      if (String(url).endsWith("/connector-imports")) {
        return new Response(JSON.stringify({ detail: "Import job not found." }), { status: 404 });
      }
      return new Response(JSON.stringify({ id: "cn_1", name: "Drive", provider: "github", enabled: true, version: 4, has_credentials: true, config: {} }), { status: 200 });
    });
    vi.stubGlobal("fetch", fetchMock);
    const patch = buildConnectorBody({ ...bodyInput, id: "cn_1" });
    await updateConnector("workspace", "acme", "cn_1", 3, patch, false);
    const update = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(update[0]).toBe("/api/v1/workspaces/acme/connectors/cn_1");
    expect(update[1].headers).toMatchObject({ "If-Match": '"3"' });
    expect(JSON.parse(String(update[1].body)).provider).toBeUndefined();

    const payload: ImportCreate = {
      resource_id: "cn_1",
      acknowledge_reader_access: true,
      watch: true,
      selections: [{ remote_id: "dir", kind: "folder" }],
    };
    await expect(createImport("handbook", payload, false)).rejects.toMatchObject({ status: 404, message: "Import job not found." });
    const call = fetchMock.mock.calls[1] as unknown as [string, RequestInit];
    expect(call[0]).toBe("/api/v1/collections/handbook/connector-imports");
    const sent = JSON.parse(String(call[1].body));
    expect(sent).toEqual(payload);
    expect(sent.readers).toBeUndefined();
    expect(sent.secret).toBeUndefined();
    expect(sent.admin_publish_ack).toBeUndefined();

    fetchMock.mockResolvedValueOnce(new Response(JSON.stringify({ providers: [] }), { status: 200 }));
    await expect(listConnectorProviders()).resolves.toEqual([]);
    fetchMock.mockResolvedValueOnce(new Response(JSON.stringify([{ id: "cn_1", name: "Drive", provider: "github", secret: "leaked-value", has_credentials: true, config: {} }]), { status: 200 }));
    expect(JSON.stringify(await listConnectors("platform", "t"))).not.toContain("leaked-value");
  });

  it("covers every locale with the same placeholders", () => {
    const keys = Object.keys(CONNECTOR_COPY.en) as ConnectorCopyKey[];
    for (const locale of SUPPORTED_LOCALES) {
      expect(Object.keys(CONNECTOR_COPY[locale]).sort()).toEqual([...keys].sort());
      for (const key of keys) {
        expect(connectorText(locale, key).length).toBeGreaterThan(0);
        expect(connectorText(locale, key).match(/\{(\w+)\}/g) ?? []).toEqual(connectorText("en", key).match(/\{(\w+)\}/g) ?? []);
      }
    }
    expect(connectorText("zh", "selected", { count: 2 })).toContain("2");
    expect(connectorText("ja", "kbNote", { kb: "handbook" })).toContain("handbook");
    expect(connectorText("de", "progress", { status: "running", discovered: 4, failed: 1 })).toContain("4");
  });
});
