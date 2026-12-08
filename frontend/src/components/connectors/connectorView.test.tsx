import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { ConnectorFields } from "./ConnectorFields";
import { ConnectorProviderBadge, connectorProviderOf } from "./ConnectorProviderBadge";
import { connectorText } from "./copy";
import type { ProviderField } from "./types";

const text = (key: Parameters<typeof connectorText>[1]) => connectorText("en", key);
const field: ProviderField = { key: "token", label: "token", kind: "secret" };

describe("connector views", () => {
  it("keeps a saved secret out of the form until replace is chosen", () => {
    const kept = renderToStaticMarkup(
      <ConnectorFields
        fields={[field]}
        config={{}}
        credentialMode="keep"
        credentialValues={{ token: "typed-secret" }}
        hasCredentials
        text={text}
        onConfig={() => undefined}
        onCredential={() => undefined}
        onCredentialMode={() => undefined}
      />,
    );
    expect(kept).toContain("Keep saved secret");
    expect(kept).toContain("Replace secret");
    expect(kept).toContain("Clear saved secret");
    expect(kept).not.toContain("typed-secret");
    expect(kept).not.toContain("password");

    const replacing = renderToStaticMarkup(
      <ConnectorFields
        fields={[field]}
        config={{}}
        credentialMode="replace"
        credentialValues={{ token: "" }}
        hasCredentials
        text={text}
        onConfig={() => undefined}
        onCredential={() => undefined}
        onCredentialMode={() => undefined}
      />,
    );
    expect(replacing).toContain("connector-secret-token");
    expect(replacing).toContain('value=""');
    expect(replacing).toContain("new-password");
  });

  it("shows the issuer label only for a connector document source", () => {
    const source = { kind: "connector", issuer_label: " GitHub " };
    expect(connectorProviderOf({ source })).toBe("GitHub");
    expect(connectorProviderOf({ source: { kind: "connector", issuer_label: "  " } })).toBeNull();
    expect(connectorProviderOf({ source: { kind: "upload", issuer_label: "GitHub" } })).toBeNull();
    expect(connectorProviderOf({})).toBeNull();
    const html = renderToStaticMarkup(<ConnectorProviderBadge doc={{ source }} />);
    expect(html).toContain("GitHub");
    expect(renderToStaticMarkup(<ConnectorProviderBadge doc={{}} />)).toBe("");
  });
});
