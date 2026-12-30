import { clearMocks, mockIPC } from "@tauri-apps/api/mocks";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { readable, reasonOf } from "../src/core/said";
import { createSettingsView } from "../src/settings/settingsView";
import { tauriSettingsApi } from "../src/settings/tauriSettingsApi";
import { tauriVoiceSetup } from "../src/transport/tauriVoiceSetup";
import { asCore } from "./asCore";
import { FakeSettingsApi } from "./fakeSettingsApi";

const refused = asCore("core.settings.streamingNeeds");
let root: HTMLElement;
beforeEach(() => {
  root = document.createElement("main");
  document.body.replaceChildren(root);
  Element.prototype.scrollIntoView = () => {}; // jsdom has no layout, so it has none
});
afterEach(clearMocks);

it("rejects with the core's sentence in English for a log, and shows it in the interface's language", async () => {
  mockIPC(() => Promise.reject(refused));
  const api = tauriSettingsApi("mac");
  for (const call of [() => api.save({} as never), () => api.storeKey("GEMINI_API_KEY", "k"), () => api.openUpdate(), () => tauriVoiceSetup.choose("gemini")]) {
    const error = await call().then(() => null, (failure: unknown) => failure);
    expect(error).toBeInstanceOf(Error);
    expect([String(error), reasonOf(error, "zh-CN")]).toEqual(["Error: Streaming needs a Gemini API key.", "“边听边执行”需要 Gemini API 密钥。"]);
  }
});

it.each<[string, unknown, string]>([
  ["the system's own words", "No space left on device (os error 28)", "No space left on device (os error 28)"],
  ["an error of the page", new Error("offline"), "offline"],
  ["a sentence that nobody wrapped", refused, "“边听边执行”需要 Gemini API 密钥。"],
  ["something that is no sentence", { text: 5, say: null }, "[object Object]"],
  ["a sentence without a code", { text: "It broke.", say: { values: {} } }, "[object Object]"],
  ["a sentence without values", { text: "It broke.", say: { code: "core.keys.empty", values: null } }, "[object Object]"],
  ["a code without a sentence", { say: { code: "core.keys.empty", values: {} } }, "[object Object]"],
  ["nothing", undefined, "undefined"],
])("shows %s", async (_, thrown, shown) => {
  expect(reasonOf(thrown, "zh-CN")).toBe(shown);
  const wrapped = await readable(Promise.reject(thrown)).catch((error: unknown) => error);
  expect(reasonOf(wrapped, "zh-CN").replace("Error: ", "")).toBe(shown);
});

const settings = async (pane: string, set: (api: FakeSettingsApi) => void): Promise<void> => {
  const api = new FakeSettingsApi();
  api.settings.uiLanguage = "zh-CN";
  set(api);
  await createSettingsView(root, api, pane, true);
  await vi.waitFor(() => expect(root.querySelector(".pane-body")).not.toBeNull());
};
const alerts = (): string[] => [...root.querySelectorAll("[role=alert]")].map((each) => each.textContent ?? "").filter((text) => text !== "");
const rejects = (code: string, values = {}) => async (): Promise<never> => readable(Promise.reject(asCore(code, values)));

it("says in Chinese why a setting was not saved", async () => {
  await settings("privacy", (api) => (api.save = rejects("core.settings.anotherVoice")));
  root.querySelector<HTMLInputElement>("input[type=checkbox]")!.click();
  await vi.waitFor(() => expect(alerts()).toEqual(["已保存的是另一种语音。请在语音页重新选择此语音。"]));
});

it("says in Chinese why the notes cannot be read, with the system's error as it is", async () => {
  await settings("notes", (api) => (api.appNotes = rejects("core.notes.unreadable", { error: "Permission denied (os error 13)" })));
  expect(alerts()).toEqual(["无法读取应用备注：Permission denied (os error 13)"]);
});

it("says why the history was not cleared and keeps it listed, until it is cleared", async () => {
  const denied = "Access is denied. (os error 5)";
  const api = new FakeSettingsApi();
  api.entries = [{ atMs: 1, request: "Export this report", mode: "act", outcome: "done", summary: "Saved it", steps: 4 }];
  const clears = vi.spyOn(api, "clearHistory").mockImplementation(() => readable(Promise.reject(denied)));
  await createSettingsView(root, api, "history", true);
  const press = (): void => [...root.querySelectorAll("button")].find((each) => each.textContent === "Clear history")!.click();
  const listed = (): string => root.querySelector("[data-part=history]")!.textContent!;
  for (const times of [1, 2]) {
    press();
    await new Promise((done) => setTimeout(done, 0));
    expect(clears).toHaveBeenCalledTimes(times);
    expect(alerts()).toEqual([denied]);
    expect(listed()).toContain("Export this report");
  }
  clears.mockRestore();
  press();
  await vi.waitFor(() => expect(listed()).toBe("No tasks yet."));
  expect(alerts()).toEqual([]);
});

it("says in Chinese why the setup was not checked, but not once other settings are saved", async () => {
  let refuse: () => void = () => {};
  const api = new FakeSettingsApi();
  api.settings.uiLanguage = "zh-CN";
  api.checkSetup = () => readable(new Promise((_, reject) => (refuse = () => reject(asCore("core.checks.busy")))));
  const view = await createSettingsView(root, api, "models", true);
  const press = (): void => root.querySelector<HTMLButtonElement>("[data-part=setup-check] button")!.click();
  const said = "测试连接前，请先停止语音和任务，并退出演示模式和隐私模式。";
  press();
  refuse();
  await vi.waitFor(() => expect(root.textContent).toContain(said));
  press();
  view.update({ ...api.settings, micOn: !api.settings.micOn });
  refuse();
  await new Promise((done) => setTimeout(done, 0));
  expect(root.textContent).not.toContain(said);
});

it("says in Chinese why the running apps are not listed", async () => {
  await settings("privacy", (api) => { api.settings.privateMode = true; api.runningApps = rejects("core.apps.unreadable"); });
  await vi.waitFor(() => expect(alerts()).toEqual(["无法读取运行中的应用列表。"]));
});

it("says why there is no dictation in the language the person switches to in Settings", async () => {
  const api = new FakeSettingsApi();
  const view = await createSettingsView(root, api, "appearance", false, asCore("core.dictation.off"));
  expect(root.textContent).toContain("Dictation is off on this Mac.");
  api.settings.uiLanguage = "zh-CN";
  view.update(structuredClone(api.settings));
  await vi.waitFor(() => expect(root.textContent).toContain("这台 Mac 的听写未开启。"));
  expect(root.textContent).not.toContain("Dictation is off on this Mac.");
  await view.show("voice");
  expect(root.textContent).toContain("这台 Mac 的听写未开启。");
});

it("reads only the saved public chat fields and never asks to listen after a save", async () => {
  const calls: string[] = [];
  mockIPC((command) => {
    calls.push(command);
    if (command === "get_settings") return { voiceChatAddress: "https://api.deepseek.com", voiceChatModel: null };
    return undefined;
  });
  expect(await tauriVoiceSetup.chatServer()).toEqual({ address: "https://api.deepseek.com", model: "" });
  await tauriVoiceSetup.saveChatServer("https://api.deepseek.com", "", "");
  expect(calls).toEqual(["get_settings", "save_voice_chat"]);
});
