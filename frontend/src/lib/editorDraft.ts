export interface EditorDraft {
  markdown: string;
  savedAt: number;
  version: number;
}

export function readEditorDraft(key: string): EditorDraft | null {
  try {
    const raw = localStorage.getItem(key);
    if (!raw) return null;
    const draft = JSON.parse(raw) as EditorDraft | null;
    return draft && typeof draft.markdown === "string" && Number.isFinite(draft.savedAt)
      && Number.isFinite(draft.version) ? draft : null;
  } catch {
    return null;
  }
}

export function writeEditorDraft(key: string, draft: EditorDraft): void {
  localStorage.setItem(key, JSON.stringify(draft));
}

export function removeEditorDraft(key: string): void {
  try {
    localStorage.removeItem(key);
  } catch {
    // Storage may be unavailable.
  }
}
