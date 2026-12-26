// @vitest-environment node
import { spawnSync } from "node:child_process";
import { cpSync, mkdirSync, mkdtempSync, realpathSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { afterEach, expect, it } from "vitest";
import { serializeCommand } from "../src/core/protocol";

const repo = resolve(import.meta.dirname, "..");
let root = "";

afterEach(() => rmSync(root, { recursive: true, force: true }));

it("the native duplex replay's controller writes only commands to stdout when Vite has something to say", () => {
  root = realpathSync.native(mkdtempSync(join(tmpdir(), "duplex-controller-")));
  cpSync(join(repo, "src"), join(root, "src"), { recursive: true });
  for (const shared of ["providers.json", "messages.json"]) {
    cpSync(join(repo, "bridge/openskydive_bridge", shared), join(root, "bridge/openskydive_bridge", shared));
  }
  writeFileSync(join(root, "package.json"), "{}");
  // Vite's record of a start with another lockfile: it announces that it prepares the dependencies again.
  const cache = join(root, "node_modules/.vite/deps");
  mkdirSync(cache, { recursive: true });
  writeFileSync(join(cache, "_metadata.json"), JSON.stringify({ lockfileHash: "other", optimized: {}, chunks: {} }));

  const ran = spawnSync(process.execPath, [join(repo, "qa/replay/duplex_controller.mjs")], {
    cwd: root,
    env: { ...process.env, OPENSKYDIVE_QA_QWEN_SCRIPT: "en" },
    input: "",
    encoding: "utf8",
  });

  expect(ran.status).toBe(0);
  expect(ran.stderr).toContain("Re-optimizing dependencies");
  expect(ran.stdout.trim().split("\n")).toEqual([
    serializeCommand({ type: "set_live_voice", on: true, voice_provider: "qwen", voice_answers: true, ui: ["voice_number"] }),
    serializeCommand({ type: "set_live_voice", on: false, why: "closing" }),
  ]);
}, 30_000);
