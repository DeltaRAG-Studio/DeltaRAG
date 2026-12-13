import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderToStaticMarkup } from "react-dom/server";
import { expect, it } from "vitest";
import { AboutOverview } from "./AboutOverview";
import { APP_VERSION, releaseNotesFor } from "./aboutContent";

it("links to the project website and shows the packaged release first", () => {
  const client = new QueryClient();
  const html = renderToStaticMarkup(
    <QueryClientProvider client={client}><AboutOverview /></QueryClientProvider>,
  );
  expect(html).toContain('href="https://deltarag.org" target="_blank" rel="noopener noreferrer"');
  expect(html).toContain(">deltarag.org<");
  for (const locale of ["en", "zh", "ja"] as const) {
    const notes = releaseNotesFor(locale);
    expect(new Set(notes.map((note) => note.version)).size).toBe(notes.length);
    expect(notes[0].version).toBe(`v${APP_VERSION}`);
    expect(notes.filter((note) => note.tag === "Current")).toHaveLength(1);
  }
  client.clear();
});
