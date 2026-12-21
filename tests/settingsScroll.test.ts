import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";

// jsdom has no layout, so this reads the stylesheet: the settings window scrolls only if its root element does.
// `html, body { overflow: hidden }` keeps the overlay still; the body has no fixed height, so a scrolling body alone
// grows with a long pane and nothing scrolls (Settings → Models cut off below the window, seen on a Mac).
const css = readFileSync(resolve(__dirname, "../src/styles/glass.css"), "utf8").replace(/\r\n/g, "\n"); // a Windows checkout has CRLF

function rule(selector: string): string {
  const escaped = selector.replace(/[[\]"]/g, "\\$&");
  const match = css.match(new RegExp(`(?:^|\\n)${escaped}\\s*\\{([^}]*)\\}`));
  return match?.[1] ?? "";
}

describe("the settings window", () => {
  it("scrolls its root, since html and body are overflow hidden for the overlay", () => {
    expect(rule("html,\nbody")).toMatch(/overflow:\s*hidden/);
    expect(rule('[data-view="settings"]')).toMatch(/overflow(-y)?:\s*auto/);
  });
});
