// Offline self-test of how cdp.mjs starts and ends Chrome (a slow start is waited for, a Chrome that ends is reported at
// once, its profile is deleted though its helpers still write) and of how selftest.mjs waits for the server's copy of a
// result; and that the form demo's page (qa/live/form_page.html) shows an operation when it is made, not at its next poll.
//
//   node --test qa/demo/selftest_cdp.mjs
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import fsPromises from "node:fs/promises";
import { syncBuiltinESMExports } from "node:module";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { chromePath } from "./cdp.mjs";
import { postedResult } from "./selftest.mjs";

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

test("two pages open at once are each driven by their own Chrome", { timeout: 80_000 }, async (t) => {
  t.mock.method(Math, "random", () => 0.5); // the same pick for both, had the port been picked at random
  const openPage = await openPageWith(t, "both", `exec "${REAL}" "$@"`);
  const first = await openPage("data:text/html,<title>first</title>");
  try {
    const second = await openPage("data:text/html,<title>second</title>");
    try {
      assert.equal(await second.eval("document.title"), "second");
      assert.equal(await first.eval("document.title"), "first");
    } finally { await second.close(); }
  } finally { await first.close(); }
});

// A Chrome with a helper process that writes into the profile until a second after Chrome itself has ended.
const LATE_WRITER = `
for arg; do case $arg in --user-data-dir=*) profile=\${arg#*=};; esac; done
printf %s "$profile" > "$0.profile"
(
  i=0; write() { i=$(((i+1)%50)); echo > "$profile/Default/late$i"; }
  while kill -0 $$; do write; done
  sleep 1 & late=$!
  while kill -0 $late; do write; done
) 2>/dev/null &
exec "${REAL}" "$@"`;

test("closing a page deletes the profile that Chrome's helpers still write to", { timeout: 80_000 }, async (t) => {
  const openPage = await openPageWith(t, "writes", LATE_WRITER);
  const page = await openPage("about:blank");
  const profile = readFileSync(`${process.env.DEMO_CHROME}.profile`, "utf8");
  assert.ok(existsSync(join(profile, "Default")), "Chrome has no profile to delete");
  await page.close();
  assert.ok(!existsSync(profile), "the profile is still there");
});

test("closing a page gives up after 5 s on a profile that cannot be deleted", { timeout: 80_000 }, async (t) => {
  const openPage = await openPageWith(t, "refused", `exec "${REAL}" "$@"`);
  const page = await openPage("about:blank");
  let profile;
  const refuse = async (path) => { profile = path; throw Object.assign(new Error("refused"), { code: "ENOTEMPTY" }); };
  const mock = t.mock.method(fsPromises, "rm", refuse);
  syncBuiltinESMExports();
  const began = Date.now();
  try {
    await assert.rejects(page.close(), { code: "ENOTEMPTY" });
  } finally {
    mock.mock.restore();
    syncBuiltinESMExports();
  }
  const took = Date.now() - began;
  await fsPromises.rm(profile, { recursive: true, maxRetries: 3, retryDelay: 100 });
  assert.ok(took >= 5000 && took < 7000, `it gave up after ${took} ms`);
});

// What a server would answer, one copy a read.
const reads = (...copies) => Object.assign(async () => copies.shift(), { left: () => copies.length });
const PAGE = { started_at: 2, ok: true };

test("the server's copy is taken once it is the page's own", async () => {
  const read = reads({}, { started_at: 1, ok: true }, { started_at: 2, ok: false }, PAGE);
  assert.equal(await postedResult(read, PAGE, 5000), PAGE);
  assert.equal(read.left(), 0);
});

test("a copy that never becomes the page's own is returned as it is", async () => {
  const read = reads({ started_at: 1, ok: true }, PAGE);
  assert.deepEqual(await postedResult(read, PAGE, 0), { started_at: 1, ok: true });
  assert.equal(read.left(), 1);
});

// The form page on its real server, whose answers to /state are held back by `late` seconds.
async function formPage(t, late, query = "") {
  const code = `
import sys, time
from form_page import DryPage
page = DryPage()
handler = page.server.RequestHandlerClass
send = handler._send
def slow(self, code, body, ctype):
    if self.path.startswith("/state"): time.sleep(${late})
    send(self, code, body, ctype)
handler._send = slow
page.start()
print(page.url, flush=True)
sys.stdin.read()
`;
  const live = join(dirname(fileURLToPath(import.meta.url)), "..", "live");
  const server = spawn("python3", ["-c", code], { cwd: live, stdio: ["pipe", "pipe", "inherit"] });
  t.after(() => server.kill());
  const url = await new Promise((ok, fail) => {
    server.stdout.once("data", (d) => ok(String(d).trim()));
    server.once("exit", (c) => fail(new Error("the form page's server exited " + c)));
  });
  process.env.DEMO_CHROME = REAL;
  const page = await (await import("./cdp.mjs?form")).openPage(url + query);
  t.after(() => page.close());
  return page;
}

// The status line right after each operation, every one shown until 1.5 s later, and what the server has in the end.
const FORM_RUN = `(async () => {
  const status = document.getElementById("status"), shown = [];
  new MutationObserver((changes) => changes.forEach((c) => c.addedNodes.forEach((n) => shown.push(n.data))))
    .observe(status, {childList: true});
  const now = [];
  const made = (act) => { act(); now.push(status.textContent); };
  const name = document.getElementById("name");
  made(() => { name.focus(); name.value = "Ada"; name.dispatchEvent(new Event("input")); });
  await new Promise((r) => setTimeout(r, 70));
  made(() => document.querySelector("[data-fruit=Banana]").click());
  const star = document.getElementById("star"), box = star.getBoundingClientRect();
  made(() => star.dispatchEvent(new MouseEvent("click", {clientX: box.left + 45, clientY: box.top + 45})));
  made(() => document.getElementById("submit").click());
  await new Promise((r) => setTimeout(r, 1500));
  return JSON.stringify({now, shown, server: await (await fetch("/state")).json()});
})()`;
const LINES = [
  "name: Ada   fruit: -   starred: no   submitted: no",
  "name: Ada   fruit: Banana   starred: no   submitted: no",
  "name: Ada   fruit: Banana   starred: yes   submitted: no",
  "name: Ada   fruit: Banana   starred: yes   submitted: yes",
];

for (const late of [0, 0.3]) {
  test(`the form page shows each operation at once and never the state before it (/state ${late} s late)`, { timeout: 80_000 }, async (t) => {
    const page = await formPage(t, late);
    const run = JSON.parse(await page.eval(FORM_RUN));
    assert.deepEqual(run.now, LINES);
    assert.deepEqual(run.shown, LINES); // one render an operation, and none by a poll
    assert.deepEqual(run.server, { name: "Ada", fruit: "Banana", starred: true, submitted: true });
  });
}

// The variant late_reads.py counts on: the result comes the given time later, not before it and not by a poll.
test("the form page with ?late=400 shows an operation 400 ms after it", { timeout: 80_000 }, async (t) => {
  const page = await formPage(t, 0, "?late=400");
  const run = JSON.parse(await page.eval(`(async () => {
    const status = document.getElementById("status"), before = status.textContent, began = performance.now();
    document.querySelector("[data-fruit=Banana]").click();
    const now = status.textContent;
    while (status.textContent === before && performance.now() - began < 5000) await new Promise((r) => setTimeout(r, 5));
    return JSON.stringify({before, now, then: status.textContent, ms: performance.now() - began});
  })()`));
  assert.equal(run.now, run.before);
  assert.equal(run.then, "name: -   fruit: Banana   starred: no   submitted: no");
  assert.ok(run.ms >= 395, `shown after ${run.ms} ms`);
});
