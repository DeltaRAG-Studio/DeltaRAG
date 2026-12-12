import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { api } from "@/api/client";
import { Input } from "@/components/ui/primitives";
import { Switch } from "@/components/ui/Switch";
import { useI18n } from "@/i18n";

export function useFormalPublication(collection: string, enabled = true) {
  const { data: collections = [] } = useQuery({
    queryKey: ["collections"],
    queryFn: api.listCollections,
    enabled,
  });
  const formalOnly = collections.find((col) => col.name === collection)?.formal_only === true;
  const [confirmed, setConfirmed] = useState(false);
  const [validFrom, setValidFrom] = useState("");
  const date = validFrom.trim();
  const dated = /(?:Z|[+-]\d{2}:\d{2})$/i.test(date) && Number.isFinite(Date.parse(date));
  return {
    formalOnly, confirmed, setConfirmed, validFrom, setValidFrom, dated,
    needsConfirmation: formalOnly && (!confirmed || !dated),
    publicationStatus: formalOnly && confirmed && dated ? ("published" as const) : undefined,
  };
}

type Props = { publication: ReturnType<typeof useFormalPublication>; disabled: boolean };

export function EffectiveDate({ publication, disabled }: Props) {
  const { t } = useI18n();
  const { formalOnly, validFrom, setValidFrom, setConfirmed, dated } = publication;
  return (
    <label className="block space-y-1">
      <span className="text-[11px] font-medium text-fg-secondary">
        {t(formalOnly ? "upload.formalEffectiveAt" : "upload.effectiveAt")}
      </span>
      <Input
        required={formalOnly}
        aria-invalid={formalOnly && !!validFrom && !dated}
        placeholder={formalOnly ? "2026-01-01T00:00:00+08:00" : t("upload.effectiveAtPlaceholder")}
        value={validFrom}
        onChange={(e) => { setValidFrom(e.target.value); setConfirmed(false); }}
        disabled={disabled}
        className="font-mono text-xs sm:text-[11px]"
      />
    </label>
  );
}

export function PublicationConfirmation({ publication, disabled }: Props) {
  const { t } = useI18n();
  if (!publication.formalOnly) return null;
  return (
    <label className="flex cursor-pointer items-center gap-2 rounded-md border border-hairline p-2.5 text-xs">
      <Switch checked={publication.confirmed} disabled={disabled || !publication.dated}
        onChange={(e) => publication.setConfirmed(e.target.checked)} />
      {t("upload.confirmPublished")}
    </label>
  );
}
