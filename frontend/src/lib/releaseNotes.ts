export type ReleaseNoteBlock = { kind: "heading" | "item" | "text"; text: string };

function stripInline(text: string): string {
  return text
    .replace(/!\[[^\]]*\]\([^)]*\)/g, "")
    .replace(/\[([^\]]+)\]\([^)]*\)/g, "$1")
    .replace(/`{1,3}([^`]+)`{1,3}/g, "$1")
    .replace(/(\*\*|__)(.*?)\1/g, "$2")
    .replace(/(\*|_)(.*?)\1/g, "$2")
    .replace(/^\s*>\s?/, "")
    .trim();
}

/** Turns a GitHub release Markdown body into lightweight blocks for the in-app dialog. */
export function parseReleaseBody(body: string, maxBlocks = 60): ReleaseNoteBlock[] {
  if (!body) return [];
  const blocks: ReleaseNoteBlock[] = [];
  const lines = body.replace(/\r\n/g, "\n").replace(/<!--[\s\S]*?-->/g, "").split("\n");

  for (const rawLine of lines) {
    const line = rawLine.trim();
    if (!line) continue;
    if (/^[-*_]{3,}$/.test(line)) continue;
    if (/^full changelog:/i.test(line)) continue;

    const heading = line.match(/^#{1,6}\s+(.*)$/);
    if (heading) {
      const text = stripInline(heading[1]);
      if (text) blocks.push({ kind: "heading", text });
      continue;
    }

    const bullet = line.match(/^[-*+]\s+(.*)$/);
    if (bullet) {
      const text = stripInline(bullet[1]).replace(/^\[[ xX]\]\s*/, "");
      if (text) blocks.push({ kind: "item", text });
      continue;
    }

    const numbered = line.match(/^\d+[.)]\s+(.*)$/);
    if (numbered) {
      const text = stripInline(numbered[1]);
      if (text) blocks.push({ kind: "item", text });
      continue;
    }

    const text = stripInline(line);
    if (text) blocks.push({ kind: "text", text });
  }

  return blocks.slice(0, maxBlocks);
}
