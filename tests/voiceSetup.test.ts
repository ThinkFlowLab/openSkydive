import { beforeEach, describe, expect, it } from "vitest";
import { CLOUD_SOURCES, VoiceChecklist } from "../src/ui/voiceChecklist";
import { button, FakeVoiceSetup, settle, text } from "./fakeVoiceSetup";

let api: FakeVoiceSetup;
beforeEach(() => {
  document.body.innerHTML = "";
  api = new FakeVoiceSetup();
});

describe("the checklist", () => {
  let list: VoiceChecklist;
  let changes: number;
  beforeEach(async () => {
    changes = 0;
    list = new VoiceChecklist(api, () => void changes++, () => {}, "en");
    document.body.append(list.node);
    list.show(CLOUD_SOURCES.gemini);
    await settle();
  });

  it("asks before it uses a key found on this computer", async () => {
    expect(text("[data-part=voice-key]")).toContain("Found GEMINI_API_KEY on this computer");
    expect([api.source, list.ready]).toEqual(["dictation", false]);
    button("Use this key").click();
    await settle();
    expect(api.source).toBe("gemini");
    expect(text("[data-part=voice-key]")).toContain("Gemini key added");
  });

  it("opens the page for a key, and says why it did not open, with the pasted key still there", async () => {
    api.keys["gemini"] = { state: "missing", variables: ["GEMINI_API_KEY"], demo: false };
    list.show(CLOUD_SOURCES.openai);
    list.show(CLOUD_SOURCES.gemini);
    await settle();
    expect(text("[data-part=voice-key]")).toContain("Get one at aistudio.google.com/apikey. It is kept");
    const key = document.querySelector<HTMLInputElement>("[data-part=voice-key] input")!;
    key.value = "half a key";
    button("aistudio.google.com/apikey").click();
    await settle();
    expect(api.pages).toEqual(["google"]);
    api.refuse = "No browser";
    button("aistudio.google.com/apikey").click();
    button("aistudio.google.com/apikey").click();
    await settle();
    expect([...document.querySelectorAll("[data-part=voice-key] [role=alert]")].map((each) => each.textContent)).toEqual(["No browser"]);
    expect([key.isConnected, key.value]).toEqual([true, "half a key"]);
    api.refuse = null;
    button("aistudio.google.com/apikey").click();
    await settle();
    expect(document.querySelector("[data-part=voice-key] [role=alert]")!.textContent).toBe("");
  });

  it("downloads the models only on a click, shows how far it is, and is ready after", async () => {
    button("Use this key").click();
    await settle();
    expect(text("[data-part=voice-models]")).toContain("135 MB from GitHub");
    expect(api.downloads).toBe(0);
    button("Download").click();
    expect(text("[data-part=voice-models]")).toContain(" 0%");
    api.progress(27, 100);
    expect(text("[data-part=voice-models]")).toContain("27%");
    expect(list.ready).toBe(false);
    api.finish();
    await settle();
    expect(text("[data-part=voice-models]")).toBe("Speech models are on this computer");
    expect([list.ready, changes > 0]).toEqual([true, true]);
    expect(text("strong")).toBe("Cloud voice is ready");
  });

  it("follows a download that another window started, and checks again when it ends", async () => {
    api.progress(40, 100);
    expect(text("[data-part=voice-models]")).toContain("40%");
    list.show(CLOUD_SOURCES.openai);
    await settle();
    expect(text("[data-part=voice-models]")).toContain("40%");
    api.finish();
    await settle();
    expect(text("[data-part=voice-models]")).toBe("Speech models are on this computer");
    expect(api.downloads).toBe(0);
  });

  it("says that a download runs already, then shows how far it is", async () => {
    api.download = async () => Promise.reject(new Error("The speech models are already downloading."));
    button("Download").click();
    await settle();
    expect(text("[data-part=voice-models]")).toContain("already downloading");
    api.progress(41, 100);
    expect(text("[data-part=voice-models]")).toBe("Downloading the speech models: 41%");
  });

  it("drops the word of another window's download once the models are there, and on opening again", async () => {
    api.download = async () => Promise.reject(new Error("The speech models are already downloading."));
    button("Download").click();
    await settle();
    list.show(CLOUD_SOURCES.gemini);
    await settle();
    expect(text("[data-part=voice-models]")).not.toContain("already downloading");
    button("Download").click();
    await settle();
    api.finish();
    await settle();
    expect(text("[data-part=voice-models]")).toBe("Speech models are on this computer");
  });

  it("says why a download failed and offers it again", async () => {
    button("Download").click();
    api.fail("Couldn't download the models: no route to host");
    await settle();
    expect(text("[data-part=voice-models]")).toContain("no route to host");
    expect(button("Download").disabled).toBe(false);
  });

  it("keeps a pasted key while a download goes on, stores it once, on Enter, and picks that voice", async () => {
    api.keys.openai = { state: "missing", variables: ["OPENAI_API_KEY"], demo: false };
    list.show(CLOUD_SOURCES.openai);
    await settle();
    expect(text("[data-part=voice-key]")).toContain("platform.openai.com/api-keys");
    const input = document.querySelector("input[type=password]") as HTMLInputElement;
    input.value = " sk-test ";
    button("Download").click();
    api.progress(1, 100);
    expect(document.querySelector("input[type=password]")).toBe(input);
    input.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter" }));
    expect([input.disabled, button("Save key").disabled]).toEqual([true, true]);
    await settle();
    expect([api.stored, api.source]).toEqual([[["OPENAI_API_KEY", "sk-test"]], "openai"]);
    expect(text("[data-part=voice-key]")).toContain("OpenAI key added");
    expect(document.body.innerHTML).not.toContain("sk-test");
  });

  it("does not store an empty key, and says when one could not be stored", async () => {
    api.keys.openai = { state: "missing", variables: ["OPENAI_API_KEY"], demo: false };
    list.show(CLOUD_SOURCES.openai);
    await settle();
    button("Save key").click();
    await settle();
    expect(api.stored).toEqual([]);
    api.refuse = "The keychain is locked";
    (document.querySelector("input[type=password]") as HTMLInputElement).value = "sk-test";
    button("Save key").click();
    await settle();
    expect(text("[data-part=voice-key]")).toContain("The keychain is locked");
    expect(api.source).toBe("dictation");
  });

  it("lets a refused key be sent again", async () => {
    api.keys.openai = { state: "missing", variables: ["OPENAI_API_KEY"], demo: false };
    list.show(CLOUD_SOURCES.qwen);
    await settle();
    (document.querySelector("[aria-label=Region]") as HTMLSelectElement).value = "cn-beijing";
    api.refuseWorkspace = "No";
    button("Save").click();
    await settle();
    expect([button("Save").disabled, text("[data-part=voice-key] [role=alert]")]).toEqual([false, "No"]);
  });

  it("says that it checks until both answers are there", async () => {
    let answer = (): void => {};
    api.models = () => new Promise((done) => (answer = () => done({ missingBytes: 0, problem: null })));
    list.show(CLOUD_SOURCES.openrouter);
    api.progress(1, 2);
    api.finish();
    await settle();
    list = new VoiceChecklist(api, () => {}, () => {}, "en");
    document.body.replaceChildren(list.node);
    list.show(CLOUD_SOURCES.openrouter);
    await settle();
    expect(text("strong")).toBe("Checking what cloud voice needs");
    answer();
    await settle();
    expect(text("strong")).toBe("Cloud voice is ready");
  });

  it("asks for the workspace a provider needs, and only for a key that is missing", async () => {
    list.show(CLOUD_SOURCES.qwen);
    await settle();
    expect(document.querySelector("[aria-label=Region]")).not.toBeNull();
    expect(document.querySelector("[aria-label='DashScope key']")?.getAttribute("placeholder")).toContain("Key found");
    api.keys.qwen = { state: "missing", variables: ["DASHSCOPE_API_KEY", "DASHSCOPE_REGION"], demo: false };
    list.show(CLOUD_SOURCES.qwen);
    await settle();
    button("Save").click();
    expect(text("[data-part=voice-key] [role=alert]")).toBe("Paste your DashScope key.");
  });

  it("ignores a late answer for a voice picked earlier", async () => {
    const late = api.holdKey();
    list.show(CLOUD_SOURCES.gemini);
    list.show(CLOUD_SOURCES.qwen);
    await settle();
    late();
    await settle();
    expect(document.querySelector("[aria-label=Region]")).not.toBeNull();
  });

  it("says that Demo has no cloud voice, whatever is set up", async () => {
    api.keys.gemini = { state: "ready", variables: ["GEMINI_API_KEY"], demo: true };
    api.missing = { missingBytes: 0, problem: null };
    list.show(CLOUD_SOURCES.gemini);
    await settle();
    expect(text("[data-part=voice-key]")).toContain("Demo");
    expect(list.ready).toBe(false);
  });

  it("offers no download that cannot help", async () => {
    api.missing = { missingBytes: 5, problem: "Python packages are not installed: sherpa_onnx." };
    list.show(CLOUD_SOURCES.gemini);
    await settle();
    expect(text("[data-part=voice-models]")).toContain("sherpa_onnx");
    expect(() => button("Download")).toThrow();
  });

  it("needs no speech models for GPT-Live, and OpenAI's key", async () => {
    api.keys["gpt-live"] = { state: "missing", variables: ["OPENAI_API_KEY"], demo: false };
    list.show(CLOUD_SOURCES["gpt-live"]);
    await settle();
    expect((document.querySelector("[data-part=voice-models]") as HTMLElement).hidden).toBe(true);
    expect(text("strong")).toBe("Cloud voice is off. 1 thing left to set up");
    (document.querySelector("input[type=password]") as HTMLInputElement).value = "sk-test";
    button("Save key").click();
    await settle();
    expect([api.stored, api.source, list.ready]).toEqual([[["OPENAI_API_KEY", "sk-test"]], "gpt-live", true]);
  });

  it("says how a chat server is set up, and asks before it uses one found here", async () => {
    api.keys["asr-chat"] = { state: "missing", variables: ["OPENSKYDIVE_LIVE_BACKEND"], demo: false };
    list.show(CLOUD_SOURCES["asr-chat"]);
    await settle();
    expect(text("[data-part=voice-key]")).toContain("Use HTTPS");
    api.keys["asr-chat"] = { state: "found", variables: [], demo: false };
    list.show(CLOUD_SOURCES["asr-chat"]);
    await settle();
    expect(api.source).toBe("dictation");
    button("Use this server").click();
    await settle();
    expect(api.source).toBe("asr-chat");
    expect(text("[data-part=voice-key]")).toContain("Your chat server is set up");
  });

  it("does not claim to know when it could not check", async () => {
    api.broken = true;
    list.show(CLOUD_SOURCES.gemini);
    await settle();
    expect(list.ready).toBeNull();
    expect(text("[data-part=voice-models]")).toContain("the runtime did not answer");
  });
});
