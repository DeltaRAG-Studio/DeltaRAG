export const RELEASE_SEEN_KEY = "deltarag-seen-release";
export const RELEASE_SEEN_EVENT = "deltarag-release-seen";

export function hasSeenRelease(version: string): boolean {
  try {
    return localStorage.getItem(RELEASE_SEEN_KEY) === version;
  } catch {
    return true;
  }
}

export function markReleaseSeen(version: string): void {
  try {
    localStorage.setItem(RELEASE_SEEN_KEY, version);
  } catch {
    // Private mode can reject storage; the dialog still closes.
  }
  window.dispatchEvent(new Event(RELEASE_SEEN_EVENT));
}
