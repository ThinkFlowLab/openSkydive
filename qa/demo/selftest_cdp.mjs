// Offline self-test of how cdp.mjs starts Chrome: a slow start is waited for, a Chrome that ends is reported at once.
//
//   node --test qa/demo/selftest_cdp.mjs
import assert from "node:assert/strict";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { chromePath } from "./cdp.mjs";

const REAL = chromePath();

// cdp.mjs reads DEMO_CHROME when it loads, and the query makes each load a module of its own.
async function openPageWith(t, name, script) {
  const dir = mkdtempSync(join(tmpdir(), "demo-chrome-stub-"));
  t.after(() => rmSync(dir, { recursive: true }));
  const stub = join(dir, name);
  writeFileSync(stub, `#!/bin/sh\n${script}\n`, { mode: 0o755 });
  process.env.DEMO_CHROME = stub;
  return (await import(`./cdp.mjs?${name}`)).openPage;
}

test("a Chrome that needs 17 s to start still opens the page", { timeout: 80_000 }, async (t) => {
  const openPage = await openPageWith(t, "slow", `sleep 17\nexec "${REAL}" "$@"`);
  const page = await openPage("data:text/html,<title>ready</title>");
  try {
    assert.equal(await page.eval("document.title"), "ready");
  } finally { await page.close(); }
});

test("a Chrome that ends while starting is reported with its exit code, without waiting", { timeout: 80_000 }, async (t) => {
  const openPage = await openPageWith(t, "ends", "exit 7");
  const began = Date.now();
  await assert.rejects(openPage("about:blank"), /Chrome ended before it answered \(exit code 7\)/);
  assert.ok(Date.now() - began < 5000, "it waited for a Chrome that had ended");
});
