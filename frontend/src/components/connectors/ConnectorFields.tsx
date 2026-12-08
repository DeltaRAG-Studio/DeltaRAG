import { Switch } from "@/components/ui/Switch";
import { Input } from "@/components/ui/primitives";
import type { ConnectorText } from "./copy";
import type { ProviderField, SecretMode } from "./types";

type FieldProps = {
  fields: ProviderField[];
  config: Record<string, string | boolean>;
  credentialMode: SecretMode;
  credentialValues: Record<string, string>;
  hasCredentials: boolean;
  disabled?: boolean;
  text: ConnectorText;
  onConfig: (key: string, value: string | boolean) => void;
  onCredential: (key: string, value: string) => void;
  onCredentialMode: (mode: SecretMode) => void;
};

export function ConnectorFields(props: FieldProps) {
  const secrets = props.fields.filter((field) => field.kind === "secret");
  return (
    <div className="space-y-3">
      {props.fields.filter((field) => field.kind !== "secret").map((field) => (
        <div key={field.key} className="space-y-1.5">
          {field.kind === "boolean" ? (
            <label className="flex items-center gap-2 text-xs text-fg-secondary">
              <Switch checked={Boolean(props.config[field.key])} disabled={props.disabled} onChange={(event) => props.onConfig(field.key, event.target.checked)} />
              {field.label}
            </label>
          ) : (
            <>
              <span className="text-[11px] font-medium text-fg-secondary">
                {field.label}{field.required ? ` · ${props.text("required")}` : ""}
              </span>
              <Input value={String(props.config[field.key] ?? "")} disabled={props.disabled} onChange={(event) => props.onConfig(field.key, event.target.value)} />
            </>
          )}
        </div>
      ))}
      {secrets.length > 0 ? (
        <div className="space-y-1.5">
          <div className="flex flex-wrap gap-3 text-[11px] text-fg-secondary">
            {props.hasCredentials ? <Radio label={props.text("secretKeep")} checked={props.credentialMode === "keep"} disabled={props.disabled} onChange={() => props.onCredentialMode("keep")} /> : null}
            <Radio label={props.text("secretReplace")} checked={props.credentialMode === "replace"} disabled={props.disabled} onChange={() => props.onCredentialMode("replace")} />
            {props.hasCredentials ? <Radio label={props.text("secretClear")} checked={props.credentialMode === "clear"} disabled={props.disabled} onChange={() => props.onCredentialMode("clear")} /> : null}
          </div>
          {props.credentialMode === "replace" ? secrets.map((field) => (
            <Input
              key={field.key}
              type="password"
              autoComplete="new-password"
              placeholder={field.label}
              disabled={props.disabled}
              value={props.credentialValues[field.key] ?? ""}
              data-testid={`connector-secret-${field.key}`}
              onChange={(event) => props.onCredential(field.key, event.target.value)}
            />
          )) : null}
        </div>
      ) : null}
    </div>
  );
}

function Radio({ label, checked, disabled, onChange }: { label: string; checked: boolean; disabled?: boolean; onChange: () => void }) {
  return (
    <label className="inline-flex items-center gap-1.5">
      <input type="radio" checked={checked} disabled={disabled} onChange={onChange} />
      {label}
    </label>
  );
}
