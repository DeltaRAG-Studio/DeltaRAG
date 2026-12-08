import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { MemoryRouter } from "react-router-dom";
import { AccessAppeal, PublicPlatformContact } from "./AccessAppeal";
import { readAccessBlock, type AccessBlock } from "./accessBlock";

const block: AccessBlock = {
  code: "access_blocked",
  scope: "workspace",
  status: "banned",
  reason: "Policy review",
  message: "blocked",
  appeal_email: "owner@example.com",
  recovery_tenant_ids: [],
  tenant_id: "lab",
};

describe("access appeal", () => {
  it("reads a moderation payload and ignores unrelated email fields", () => {
    expect(readAccessBlock({ code: "access_blocked", scope: "user", status: "disabled", appeal_email: "a@b.co" })?.appeal_email).toBe("a@b.co");
    expect(readAccessBlock({ email: "secret@example.com", status: "banned" })).toBeNull();
    expect(readAccessBlock({ code: "access_blocked", scope: "user", status: "disabled", appeal_email: "not-an-email" })?.appeal_email).toBeUndefined();
  });

  it("shows the designated contact and the public sign-in contact", () => {
    const html = renderToStaticMarkup(
      <MemoryRouter>
        <AccessAppeal block={block} />
        <PublicPlatformContact email="desk@example.com" />
      </MemoryRouter>,
    );
    expect(html).toContain("mailto:owner@example.com");
    expect(html).toContain("mailto:desk@example.com");
    expect(html).toContain("Policy review");
    expect(html).toContain('data-access-status="banned"');
  });

  it("does not invent a contact when none was returned", () => {
    const html = renderToStaticMarkup(
      <MemoryRouter>
        <AccessAppeal block={{ ...block, appeal_email: undefined, scope: "user", status: "disabled" }} />
      </MemoryRouter>,
    );
    expect(html).not.toContain("mailto:");
    expect(html).toContain('data-access-status="disabled"');
    expect(html).toContain('data-access-scope="user"');
  });
});
