// @vitest-environment jsdom
import { beforeEach, describe, expect, it } from "vitest";
import type { Settings } from "../src/settings/api";
import { VoicePane } from "../src/settings/voicePane";
import { button, FakeVoiceSetup, settle, text } from "./fakeVoiceSetup";

type VoiceSettings = Pick<Settings, "voiceSource" | "voiceOn" | "voicePictures" | "privateMode">;

let setup: FakeVoiceSetup;
let settings: VoiceSettings;
let kept: unknown[];
let refuse: string | null;
let pane: VoicePane;

const keep = async (what: unknown, change: Partial<VoiceSettings>): Promise<void> => {
  if (refuse !== null) throw new Error(refuse);
  kept.push(what);
  settings = { ...settings, ...change };
};
const select = (): HTMLSelectElement => document.querySelector("select[name=voiceSource]") as HTMLSelectElement;
const box = (name: string): HTMLInputElement => document.querySelector(`input[name=${name}]`) as HTMLInputElement;
const pick = async (source: string): Promise<void> => {
  select().value = source;
  select().dispatchEvent(new Event("change"));
  await settle();
};
const tick = async (name: string, on: boolean): Promise<void> => {
  box(name).checked = on;
  box(name).dispatchEvent(new Event("change"));
  await settle();
};
const fill = (label: string, value: string): void => {
  (document.querySelector(`[aria-label="${label}"]`) as HTMLInputElement).value = value;
};
/** The core tells every window about a saved change. */
const told = async (): Promise<void> => {
  settings = { ...settings, voiceSource: setup.source };
  pane.draw(settings);
  await settle();
};
const open = async (startsWithBar = true): Promise<void> => {
  pane = new VoicePane({
    locale: "en",
    dictation: "Your words appear in the box as you speak.",
    setup,
    keeper: {
      on: (source) => keep({ on: source }, { voiceOn: source !== null }),
      pictures: (source, pictures) => keep({ source, ...pictures }, { voicePictures: { ...settings.voicePictures, [source]: pictures } }),
    },
    startsWithBar,
  });
  document.body.replaceChildren(pane.node);
  pane.draw(settings);
  pane.open();
  await settle();
};
const ready = (): void => {
  setup.keys["gemini"] = { state: "ready", variables: ["GEMINI_API_KEY"], demo: false };
  setup.missing = { missingBytes: 0, problem: null };
};

beforeEach(async () => {
  setup = new FakeVoiceSetup();
  settings = { voiceSource: "dictation", voiceOn: null, voicePictures: {}, privateMode: false };
  [kept, refuse] = [[], null];
});

describe("the voice", () => {
  it("reads the key of a picked voice no more often than it has to", async () => {
    ready();
    await open();
    setup.asked = [];
    await pick("gemini");
    expect(setup.asked).toEqual(["gemini", "gemini"]); // for the list of what is missing, and for the pick
  });

  it.each(["ready", "found"] as const)("asks macOS again about a key that was refused once its voice is picked, and then shows it as %s", async (state) => {
    ready();
    setup.keys["gemini"] = { state, variables: ["GEMINI_API_KEY"], demo: false };
    const { key } = setup;
    let refused = true;
    setup.key = async (source, again) => {
      if (again) refused = false;
      return refused ? { state: "missing", variables: ["GEMINI_API_KEY"], demo: false } : key(source, again);
    };
    await open();
    await pick("gemini");
    expect([setup.picks, setup.wanted]).toEqual([state === "ready" ? 1 : 0, ["gemini"]]);
    expect([...document.querySelectorAll("[data-part=voice-key] input")].filter((each) => each.closest("[hidden]") === null)).toEqual([]);
  });

  it("shows the one in use, and only what that one needs", async () => {
    await open();
    expect([...select().options].map(({ label }) => label)).toEqual(
      ["Dictation", "Gemini", "GPT Realtime", "OpenRouter", "Qwen", "GPT-Live-1.2", "Local ASR + Chat"]);
    expect(select().value).toBe("dictation");
    expect(document.querySelector("[data-part=voice-cloud]")).toHaveProperty("hidden", true);
    await pick("gemini");
    expect(document.querySelector("[data-part=voice-cloud]")).toHaveProperty("hidden", false);
    expect(text("[data-part=voice-goes]")).toContain("Speech goes to Gemini");
  });

  it("keeps a voice whose key is in use at once, and asks before it uses a found key", async () => {
    await open();
    await pick("openrouter");
    expect(setup.source).toBe("openrouter");
    await pick("gemini");
    expect(setup.source).toBe("openrouter");
    expect(text("[data-part=voice-goes]")).toContain("Not in use yet");
    button("Use this key").click();
    await settle();
    await told();
    expect(setup.source).toBe("gemini");
    expect(text("[data-part=voice-goes]")).not.toContain("Not in use yet");
  });

  it("keeps only the last of two quick picks", async () => {
    await open();
    void pick("openrouter");
    await pick("dictation");
    expect(setup.source).toBe("dictation");
  });

  it("follows a voice saved elsewhere, and leaves an unfinished pick alone", async () => {
    await open();
    setup.source = "openrouter";
    await told();
    expect(select().value).toBe("openrouter");
    await pick("qwen");
    await told();
    expect(select().value).toBe("qwen");
  });

  it("keeps a pick made before the saved voice was read, and one made while another is read", async () => {
    let answer: (source: "gemini" | "openrouter") => void = () => {};
    setup.source = "gemini";
    setup.chosen = () => new Promise((done) => (answer = done));
    await open();
    await pick("qwen");
    answer("gemini");
    await settle();
    expect([select().value, text("[data-part=voice-goes]").includes("Not in use yet")]).toEqual(["qwen", true]);
    pane.draw(settings);
    await pick("openrouter");
    answer("gemini");
    await settle();
    expect([select().value, text("[data-part=voice-goes]").includes("Not in use yet")]).toEqual(["openrouter", false]);
  });

  it("says why a pick was not saved", async () => {
    await open();
    setup.refuse = "The disk is full";
    await pick("openrouter");
    expect(text("[role=alert]")).toBe("Your choice was not saved: The disk is full");
  });
});

describe("Qwen's workspace", () => {
  it("is saved with its key, and Qwen is then the voice", async () => {
    await open();
    await pick("qwen");
    fill("DashScope key", "sk-test");
    fill("Region", "cn-beijing");
    fill("Workspace ID", " llm-abc1 ");
    button("Save").click();
    await settle();
    expect(setup.saved).toEqual({ region: "cn-beijing", id: "llm-abc1" });
    expect(setup.stored).toEqual([["DASHSCOPE_API_KEY", "sk-test"]]);
    expect([setup.source, setup.picks]).toEqual(["qwen", 1]);
    expect(document.body.innerHTML).not.toContain("sk-test");
  });

  it("says what is still empty, and saves nothing", async () => {
    await open();
    await pick("qwen");
    button("Save").click();
    await settle();
    expect(text("[data-part=voice-key] [role=alert]")).toBe("Pick a region.");
    expect([setup.saved, setup.stored, setup.source]).toEqual([null, [], "dictation"]);
  });

  it("keeps what was typed when the core refuses the workspace, and stores no key", async () => {
    await open();
    await pick("qwen");
    fill("DashScope key", "sk-test");
    fill("Region", "cn-beijing");
    fill("Workspace ID", "Not An ID");
    setup.refuseWorkspace = "Enter the workspace ID as Model Studio shows it";
    button("Save").click();
    await settle();
    expect(text("[data-part=voice-key] [role=alert]")).toContain("as Model Studio shows it");
    expect((document.querySelector("[aria-label='Workspace ID']") as HTMLInputElement).value).toBe("Not An ID");
    expect(setup.stored).toEqual([]);
  });

  it("can be changed later without the key", async () => {
    setup.source = "qwen";
    setup.saved = { region: "ap-southeast-1", id: "llm-old" };
    setup.keys["qwen"] = { state: "ready", variables: ["DASHSCOPE_API_KEY", "DASHSCOPE_REGION", "DASHSCOPE_WORKSPACE_ID"], demo: false };
    settings = { ...settings, voiceSource: "qwen" };
    await open();
    button("Change").click();
    await settle();
    expect((document.querySelector("[aria-label='Workspace ID']") as HTMLInputElement).value).toBe("llm-old");
    expect((document.querySelector("[aria-label=Region]") as HTMLSelectElement).value).toBe("ap-southeast-1");
    fill("Workspace ID", "llm-new");
    button("Save").click();
    await settle();
    expect([setup.saved, setup.stored, setup.picks]).toEqual([{ region: "ap-southeast-1", id: "llm-new" }, [], 0]);
  });
});

it("a first key is a pick, also where the key itself makes Gemini the voice", async () => {
  await open();
  setup.keys["gemini"] = { state: "missing", variables: ["GEMINI_API_KEY"], demo: false };
  const { storeKey } = setup;
  setup.storeKey = async (variable, key) => {
    await storeKey(variable, key);
    setup.source = "gemini";
  };
  await pick("gemini");
  fill("Gemini key", "sk-first");
  button("Save key").click();
  await settle();
  expect(setup.picks).toBe(1);
});

it("looks again at the setup when the page opens again, unless something is typed there", async () => {
  await open();
  await pick("qwen");
  const before = setup.asked.length;
  pane.open();
  await settle();
  expect(setup.asked.length).toBe(before + 1);
  fill("Workspace ID", "llm-abc1");
  pane.open();
  await settle();
  expect(setup.asked.length).toBe(before + 1);
});

it("a saved key can be replaced", async () => {
  ready();
  setup.source = "gemini";
  settings = { ...settings, voiceSource: "gemini" };
  await open();
  button("Change").click();
  expect(text("[data-part=voice-key]")).toContain("A key set in your shell wins over it.");
  fill("Gemini key", "sk-new");
  button("Save key").click();
  await settle();
  expect(setup.stored).toEqual([["GEMINI_API_KEY", "sk-new"]]);
  expect(setup.picks).toBe(0); // no new pick: it ends no stop
});

describe("the connection test", () => {
  const said = (): string => text("[data-part=voice-check] [role=status]");
  beforeEach(async () => {
    ready();
    setup.source = "gemini";
    settings = { ...settings, voiceSource: "gemini" };
    await open();
  });

  it("runs on a click alone, once at a time, and says that a session opened", async () => {
    expect(setup.checked).toEqual([]);
    button("Test connection").click();
    expect([said(), button("Test connection").disabled]).toEqual(["Connecting…", true]);
    setup.endCheck();
    await settle();
    expect([said(), button("Test connection").disabled]).toEqual(["Connected. The connection is closed again.", false]);
    expect(document.querySelector("[data-part=voice-check] .ok")).not.toBeNull();
    expect(setup.checked).toEqual(["gemini"]);
  });

  it("says why no session opened, until another voice is picked", async () => {
    button("Test connection").click();
    setup.endCheck("Gemini refused the key.");
    await settle();
    expect(said()).toBe("Gemini refused the key.");
    expect(document.querySelector("[data-part=voice-check] .warn")).not.toBeNull();
    await pick("openrouter");
    expect(said()).toBe("");
  });

  it("forgets the answer about a key that was replaced", async () => {
    button("Test connection").click();
    setup.endCheck("Gemini refused the key.");
    await settle();
    button("Change").click();
    fill("Gemini key", "sk-new");
    button("Save key").click();
    await settle();
    expect(said()).toBe("");
  });

  it("forgets an answer when the page opens again: a key may have been changed on another page", async () => {
    button("Test connection").click();
    setup.endCheck("Gemini refused the key.");
    await settle();
    pane.open();
    await settle();
    expect(said()).toBe("");
  });

  it("drops the answer to an earlier test of the same voice", async () => {
    button("Test connection").click();
    const endFirst = setup.endCheck;
    button("Change").click();
    fill("Gemini key", "sk-new");
    button("Save key").click();
    await settle();
    button("Test connection").click();
    endFirst("Gemini refused the key.");
    await settle();
    expect(said()).toBe("Connecting…");
    setup.endCheck();
    await settle();
    expect(said()).toBe("Connected. The connection is closed again.");
  });

  it("says nothing of the last voice once another is saved elsewhere", async () => {
    button("Test connection").click();
    setup.endCheck();
    await settle();
    setup.source = "openrouter";
    await told();
    expect([select().value, said()]).toEqual(["openrouter", ""]);
  });

  it("drops an answer about a voice picked earlier", async () => {
    button("Test connection").click();
    await pick("openrouter");
    setup.endCheck("Gemini refused the key.");
    await settle();
    expect([said(), button("Test connection").disabled]).toEqual(["", false]);
  });

  it("waits for a voice that is in use, and needs no speech models", async () => {
    await pick("openai");
    expect(button("Test connection").disabled).toBe(true);
    setup.keys["openai"] = { state: "ready", variables: ["OPENAI_API_KEY"], demo: true };
    await pick("openai");
    expect(button("Test connection").disabled).toBe(true); // Demo runs no cloud voice
    setup.missing = { missingBytes: 5, problem: null };
    await pick("gemini");
    expect(button("Test connection").disabled).toBe(false);
  });
});

describe("listening when the bar opens", () => {
  beforeEach(() => {
    ready();
    setup.source = "gemini";
    settings = { ...settings, voiceSource: "gemini" };
  });

  it("is on for Gemini until it is turned off, and off for another voice until it is turned on", async () => {
    await open();
    expect(box("voiceOn").checked).toBe(true);
    await tick("voiceOn", false);
    expect(kept).toEqual([{ on: null }]);
    setup.source = "openrouter";
    settings = { ...settings, voiceOn: null };
    await told();
    expect(box("voiceOn").checked).toBe(false);
    await tick("voiceOn", true);
    expect(kept.at(-1)).toEqual({ on: "openrouter" });
  });

  it("waits until the voice is set up and in use", async () => {
    setup.missing = { missingBytes: 5, problem: null };
    await open();
    expect(box("voiceOn").disabled).toBe(true);
    ready();
    await open();
    expect(box("voiceOn").disabled).toBe(false);
    await pick("openai");
    expect(box("voiceOn").disabled).toBe(true);
    settings = { ...settings, voiceOn: true }; // left on for Gemini, which stays the saved voice
    pane.draw(settings);
    expect(box("voiceOn").checked).toBe(false);
  });

  it("goes back and says why when it could not be saved", async () => {
    await open();
    refuse = "The disk is full";
    await tick("voiceOn", false);
    expect(box("voiceOn").checked).toBe(true);
    expect(text("[data-part=voice-unsaved]")).toBe("Your choice was not saved: The disk is full");
  });

  it("is not offered where no voice starts with the bar", async () => {
    await open(false);
    expect(box("voiceOn").closest("label")?.hidden).toBe(true);
  });
});

describe("the pictures", () => {
  it("are kept for each voice, off until they are ticked, and say who gets them", async () => {
    await open();
    await pick("openrouter");
    await told();
    expect([box("pictureTask").checked, box("pictureIdle").checked]).toEqual([false, false]);
    expect(text("[data-part=voice-cloud]")).toContain("goes to OpenRouter and OpenAI");
    await tick("pictureIdle", true);
    pane.draw(settings);
    expect([box("pictureTask").disabled, box("pictureIdle").disabled]).toEqual([false, false]);
    expect(kept).toEqual([{ source: "openrouter", task: false, idle: true }]);
    await pick("gemini");
    expect(box("pictureIdle").checked).toBe(false);
    await pick("openrouter");
    expect(box("pictureIdle").checked).toBe(true);
  });
});

describe("a voice unlike the others", () => {
  const row = (name: string): HTMLElement => box(name).closest("label") as HTMLElement;
  const tested = (): boolean => !(document.querySelector("[data-part=voice-check]") as HTMLElement).hidden;

  it("GPT-Live never starts with the bar, and names its price and its limits", async () => {
    setup.keys["gpt-live"] = { state: "ready", variables: ["OPENAI_API_KEY"], demo: false };
    await open();
    await pick("gpt-live");
    expect([row("voiceOn").hidden, tested()]).toEqual([true, false]);
    for (const words of ["cannot control your desktop", "asks before each session", "60 seconds", "$0.05/min", "$0.07/min"]) expect(text("[data-part=voice-goes]")).toContain(words);
    expect(text("[data-part=voice-cloud]")).toContain("1 frame per second");
    await pick("openrouter");
    expect([row("voiceOn").hidden, tested()]).toEqual([false, true]);
  });

  it("a chat server gets the text of the speech and explicitly warns that a test may cost money", async () => {
    setup.keys["asr-chat"] = { state: "ready", variables: [], demo: false };
    await open();
    await pick("asr-chat");
    expect(text("[data-part=voice-goes]")).toContain("The text of your speech goes to your chat server");
    expect([setup.source, tested()]).toEqual(["asr-chat", true]);
    expect(text("[data-part=voice-check]")).toContain("may charge");
    button("Test connection").click();
    expect(setup.checked).toEqual(["asr-chat"]);
    setup.endCheck();
    await settle();
    expect(text("[data-part=voice-check]")).toContain("Connected.");
  });

  it("saves a chat server and edits its model without picking the voice again", async () => {
    setup.keys["asr-chat"] = { state: "missing", variables: [], demo: false };
    await open();
    await pick("asr-chat");
    fill("Chat server address", " http://localhost:8000/v1 ");
    fill("Chat model", "local");
    button("Save and use this server").click();
    await settle();
    expect(setup.chat).toEqual({ address: "http://localhost:8000/v1", model: "local" });
    expect([setup.source, setup.picks]).toEqual(["asr-chat", 1]);
    button("Edit server").click();
    expect(button("Test connection").disabled).toBe(true);
    expect((document.querySelector('[aria-label="Chat model"]') as HTMLInputElement).value).toBe("local");
    fill("Chat model", "second");
    button("Save server").click();
    await settle();
    expect(setup.chat?.model).toBe("second");
    expect([setup.picks, kept]).toEqual([1, []]);
    button("Edit server").click();
    button("Use environment settings").click();
    await settle();
    expect([setup.chat, setup.picks, kept]).toEqual([null, 1, []]);
    expect(button("Test connection").disabled).toBe(true);
  });

  it("a delayed server save cannot switch back to chat after another voice was picked", async () => {
    setup.keys["asr-chat"] = { state: "missing", variables: [], demo: false };
    const store = setup.saveChatServer;
    let finish!: () => void;
    const held = new Promise<void>((resolve) => { finish = resolve; });
    setup.saveChatServer = async (...values) => {
      await held;
      await store(...values);
    };
    await open();
    await pick("asr-chat");
    fill("Chat server address", "http://localhost:8000/v1");
    fill("Chat model", "local");
    button("Save and use this server").click();
    await settle();
    await pick("openrouter");
    expect(setup.source).toBe("openrouter");
    finish();
    await settle();
    expect(setup.chat?.model).toBe("local");
    expect([setup.source, select().value, setup.picks]).toEqual(["openrouter", "openrouter", 1]);
  });

  it("clears a pasted key on address changes and on refused saves without picking the voice", async () => {
    setup.keys["asr-chat"] = { state: "missing", variables: [], demo: false };
    await open();
    await pick("asr-chat");
    const key = document.querySelector("input[type=password]") as HTMLInputElement;
    key.value = "example";
    fill("Chat server address", "https://other.example");
    document.querySelector('[aria-label="Chat server address"]')!.dispatchEvent(new Event("input"));
    expect(key.value).toBe("");
    button("Save and use this server").click();
    await settle();
    expect(text("[data-part=voice-key]")).toContain("Enter the chat model name");
    fill("Chat model", "second");
    setup.refuse = "Server refused";
    key.value = "example";
    button("Save and use this server").click();
    await settle();
    expect(key.value).toBe("");
    expect(text("[data-part=voice-key]")).toContain("Server refused");
    expect(setup.picks).toBe(0);
  });
});

describe("what locks the page", () => {
  const locked = (): boolean => (document.querySelector("fieldset") as HTMLFieldSetElement).disabled;

  it("is a voice that is on or a task that runs, and says so", async () => {
    await open();
    expect(locked()).toBe(false);
    pane.busy(true);
    expect([locked(), text("[data-part=voice-locked]")]).toEqual([true, "Voice is on or a task runs. Stop it in the panel to change this page."]);
    pane.busy(false);
    expect([locked(), text("[data-part=voice-locked]")]).toEqual([false, ""]);
  });

  it("is Private mode too", async () => {
    settings = { ...settings, privateMode: true };
    await open();
    expect([locked(), text("[data-part=voice-locked]")]).toEqual([true, "Cloud voice is off in Private mode."]);
  });
});
