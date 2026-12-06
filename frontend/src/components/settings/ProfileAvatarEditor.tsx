import { Camera, Check, Loader2, Trash2 } from "lucide-react";
import { useId, useRef } from "react";
import { Button } from "@/components/ui/primitives";
import { useI18n } from "@/i18n";
import { cn } from "@/lib/utils";

const AVATAR_SWATCHES = [
  "#18181b", "#1d4ed8", "#0f766e", "#6d28d9",
  "#be123c", "#b45309", "#0369a1", "#3f6212",
];

interface ProfileAvatarEditorProps {
  username: string;
  avatarUrl?: string | null;
  color: string;
  busy: boolean;
  uploading: boolean;
  onUpload: (file: File) => void;
  onRemove: () => void;
  onColorChange: (color: string) => void;
}

export function ProfileAvatarEditor({
  username, avatarUrl, color, busy, uploading, onUpload, onRemove, onColorChange,
}: ProfileAvatarEditorProps) {
  const { t } = useI18n();
  const fileInput = useRef<HTMLInputElement>(null);
  const hintId = useId();

  return (
    <div className="grid max-w-2xl gap-x-6 gap-y-5 rounded-xl border border-hairline bg-sidebar/30 p-4 sm:grid-cols-[auto_minmax(0,1fr)] sm:p-5">
      {avatarUrl ? (
        <img
          src={avatarUrl}
          alt={username}
          className="h-16 w-16 rounded-full border border-hairline-strong object-cover"
        />
      ) : (
        <div
          aria-hidden="true"
          className="flex h-16 w-16 items-center justify-center rounded-full text-lg font-semibold text-white"
          style={{ backgroundColor: color }}
        >
          {username.trim().slice(0, 2).toUpperCase() || "U"}
        </div>
      )}

      <div className="min-w-0 space-y-4">
        <div className="space-y-2">
          <input
            ref={fileInput}
            type="file"
            accept="image/png,image/jpeg,image/webp,image/gif"
            className="hidden"
            onChange={(event) => {
              const file = event.target.files?.[0];
              if (file) onUpload(file);
              event.target.value = "";
            }}
          />
          <div className="flex flex-wrap items-center gap-2">
            <Button
              type="button"
              variant="secondary"
              size="sm"
              disabled={busy}
              aria-describedby={hintId}
              onClick={() => fileInput.current?.click()}
            >
              {uploading ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Camera className="h-3.5 w-3.5" />}
              {t("profile.uploadAvatar")}
            </Button>
            {avatarUrl && (
              <Button type="button" variant="ghost" size="sm" disabled={busy} onClick={onRemove}>
                <Trash2 className="h-3.5 w-3.5 text-delta-danger" />
                {t("profile.removeAvatar")}
              </Button>
            )}
          </div>
          <p id={hintId} className="text-xs leading-relaxed text-fg-muted">{t("profile.avatarHint")}</p>
        </div>

        <fieldset className="min-w-0 space-y-2">
          <legend className="text-xs font-medium text-fg-secondary">{t("profile.avatarColor")}</legend>
          <div className="flex flex-wrap gap-2">
            {AVATAR_SWATCHES.map((hex) => (
              <button
                key={hex}
                type="button"
                aria-label={hex}
                aria-pressed={color === hex}
                onClick={() => onColorChange(hex)}
                className="flex h-8 w-8 cursor-pointer items-center justify-center rounded-full transition-colors hover:bg-muted focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-fg"
              >
                <span
                  className={cn(
                    "flex h-6 w-6 items-center justify-center rounded-full",
                    color === hex && "ring-1 ring-fg ring-offset-2 ring-offset-canvas",
                  )}
                  style={{ backgroundColor: hex }}
                >
                  {color === hex && <Check className="h-3.5 w-3.5 text-white" />}
                </span>
              </button>
            ))}
          </div>
        </fieldset>
      </div>
    </div>
  );
}
