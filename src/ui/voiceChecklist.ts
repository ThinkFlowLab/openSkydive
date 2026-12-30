import type { VoiceProvider, VoiceSource } from "../core/protocol";
import { PROVIDER_LIST, type ProviderInfo } from "../core/providers";
import { reasonOf, wordsOf, type Said } from "../core/said";
import { counted, fill, fillParts, textIn, type UiLocale, type UiText } from "../i18n";
import { el, setShown, setText } from "./dom";

export type { VoiceSource };

/** Mirrors `VoiceKey` in src-tauri/src/voice_setup.rs: variable names only, never a value. */
export interface VoiceKey {
  /** `found` is on this computer, and the person has not said voice may use it. */
  state: "ready" | "found" | "missing";
  variables: string[];
  demo: boolean;
}

/** Mirrors `QwenWorkspace` in src-tauri/src/settings.rs. */
export interface QwenWorkspace {
  region: "cn-beijing" | "ap-southeast-1";
  id: string;
}

/** Mirrors `Models` in src-tauri/src/voice_setup.rs. */
export interface VoiceModels {
  missingBytes: number;
  /** What a download cannot fix. */
  problem: Said | null;
}

/** What setting up cloud voice needs from the core. Every call rejects with a message a person can read. */
export interface VoiceSetupApi {
  /** The voice in use: the one the person picked, or the one their keys decide. */
  chosen(): Promise<VoiceSource>;
  /** `again`: the person wants this voice now, so macOS may ask once more about a key that they refused. */
  key(source: VoiceSource, again: boolean): Promise<VoiceKey>;
  /** Keeps the voice, and with it the consent to use its key. It turns nothing on now. */
  choose(source: VoiceSource): Promise<void>;
  /** Saves dictation for a person who picked no voice, so that a key they give changes nothing. It ends no stop. */
  keepDictation(): Promise<void>;
  /** Keeps the key in the system keychain. It is never written to a file. */
  storeKey(variable: string, key: string): Promise<void>;
  /** The Qwen workspace saved in Settings, or null while the shell's variables decide. */
  workspace(): Promise<QwenWorkspace | null>;
  saveWorkspace(workspace: QwenWorkspace): Promise<void>;
  /** The saved chat server, without its key. Null when the environment decides. */
  chatServer(): Promise<{ address: string; model: string } | null>;
  saveChatServer(address: string, model: string, key: string): Promise<void>;
  /** Opens the page where this provider (`PROVIDER_LIST`) gives out keys. */
  openKeyPage(provider: string): Promise<void>;
  /** Opens one session with the voice in use and closes it. Rejects with why none opened. */
  check(source: VoiceSource): Promise<void>;
  models(): Promise<VoiceModels>;
  /** Fetches the missing models, and ends once they are there. */
  download(): Promise<void>;
  /** Hears how far a download is, whichever window started it, and `null` when it ends. */
  watchDownload(heard: (at: { done: number; total: number } | null) => void): void;
}

export interface CloudSource {
  id: VoiceProvider;
  /** The product's name, the same in every language; `voiceName` has the one to show. */
  label: string;
  /** What leaves this computer when the person speaks. */
  sends: keyof UiText["cloudVoice"]["goes"];
  /** Whose key pays; empty for a server the person set up, which may be on this computer. */
  keyName: string;
}

/** In the order the list shows them. */
export const CLOUD_SOURCES: Record<VoiceProvider, CloudSource> = {
  gemini: { id: "gemini", label: "Gemini", sends: "speech", keyName: "Gemini" },
  openai: { id: "openai", label: "GPT Realtime", sends: "speech", keyName: "OpenAI" },
  openrouter: { id: "openrouter", label: "OpenRouter", sends: "speech", keyName: "OpenRouter" },
  qwen: { id: "qwen", label: "Qwen", sends: "speech", keyName: "DashScope" },
  "gpt-live": { id: "gpt-live", label: "GPT-Live-1.2", sends: "speech", keyName: "OpenAI" },
  "asr-chat": { id: "asr-chat", label: "Local ASR + Chat", sends: "text", keyName: "" },
};

/** What the voice is called: the product, or for the person's own server what it does. */
export const voiceName = ({ id, label }: CloudSource, locale: UiLocale): string => (id === "asr-chat" ? textIn(locale).cloudVoice.localVoice : label);

/** Who receives what the person says. */
export const makerOf = ({ id }: CloudSource, locale: UiLocale): string => textIn(locale).cloudVoice.sources[id].maker;

/** What leaves this computer when the person speaks, and where it goes. */
export const speechGoes = (source: CloudSource, locale: UiLocale): string =>
  fill(textIn(locale).cloudVoice.goes[source.sends], { maker: makerOf(source, locale) });

/** What each picture choice sends, and when. */
export function pictureHints(source: CloudSource, locale: UiLocale): { task: string; idle: string } {
  const { pictures } = textIn(locale).cloudVoice;
  const maker = makerOf(source, locale);
  const streams = source.id === "gpt-live";
  return { task: fill(streams ? pictures.taskStream : pictures.task, { maker }), idle: fill(streams ? pictures.idleStream : pictures.idle, { maker }) };
}

function action(label: string, onClick: () => void): HTMLButtonElement {
  const node = el("button", { type: "button", class: "btn" }, [label]);
  node.addEventListener("click", onClick);
  return node;
}

/** What one part of the setup is: checked, or why it could not be. */
type Checked<T> = { is: T } | { failed: string } | null;
const known = <T>(checked: Checked<T>): T | null => (checked !== null && "is" in checked ? checked.is : null);

export const QWEN_KEY = "DASHSCOPE_API_KEY";
const KEY_VARIABLES = { gemini: "GEMINI_API_KEY", openai: "OPENAI_API_KEY", "gpt-live": "OPENAI_API_KEY", openrouter: "OPENROUTER_API_KEY" };
type WorkspaceText = UiText["voiceSetup"]["workspace"];
const regions = (text: WorkspaceText): [QwenWorkspace["region"] | "", string][] =>
  [["", text.pickRegion], ["cn-beijing", text.beijing], ["ap-southeast-1", text.singapore]];

/** What the workspace form still lacks, in words; "" when it can be saved. */
const workspaceGap = (lacksKey: boolean, region: string, text: WorkspaceText): string => (lacksKey ? text.keyGap : region === "" ? text.regionGap : "");

export function workspaceFields(
  current: QwenWorkspace | null, needsKey: boolean, label: string, locale: UiLocale,
  submit: (workspace: QwenWorkspace, pasted: string) => Promise<string>,
  useEnvironment?: (pasted: string) => Promise<string>,
): HTMLElement[] {
  const text = textIn(locale).voiceSetup.workspace;
  const key = el("input", { type: "password", spellcheck: "false", autocomplete: "off", "aria-label": text.key, placeholder: needsKey ? text.pasteKey : text.replaceKey });
  const region = el("select", { "aria-label": text.region }, regions(text).map(([value, label]) => el("option", { value }, [label])));
  const id = el("input", { type: "text", spellcheck: "false", autocomplete: "off", "aria-label": text.id, placeholder: text.id });
  const error = el("p", { class: "voice-error", role: "alert" });
  if (useEnvironment) {
    region.add(new Option(text.fromEnvironment, "env"), 0);
    region.value = "env";
    id.hidden = true;
    region.addEventListener("change", () => { id.hidden = region.value === "env"; });
  }
  if (current !== null) [region.value, id.value] = [current.region, current.id];
  const save = async (): Promise<void> => {
    const pasted = key.value.trim();
    const gap = workspaceGap(needsKey && pasted === "", region.value, text);
    const workspace = { region: region.value as QwenWorkspace["region"], id: id.value.trim() };
    const problem = gap || await (useEnvironment && region.value === "env" ? useEnvironment(pasted) : submit(workspace, pasted));
    setText(error, problem);
    if (!problem) key.value = "";
  };
  return [
    el("span", {}, [text.about]),
    key, region, id, action(label, () => void save()), error,
  ];
}

/** What cloud voice still needs for one provider, with the button that gets each thing. */
export class VoiceChecklist {
  private readonly title = el("strong");
  private readonly keyItem = el("div", { class: "voice-item", "data-part": "voice-key" });
  private readonly modelsItem = el("div", { class: "voice-item", "data-part": "voice-models" });
  readonly node = el("div", { class: "voice-checklist", "data-part": "voice-checklist", role: "status" }, [
    this.title, this.keyItem, this.modelsItem,
  ]);
  private source: CloudSource | null = null;
  /** Even a return to the same voice starts a new selection. */
  private selection = 0;
  private key: Checked<VoiceKey> = null;
  private workspace: QwenWorkspace | null = null;
  private chat: { address: string; model: string } | null = null;
  private models: Checked<VoiceModels> = null;
  /** How much of the download is done, from 0 to 100, or null when none goes on. */
  private percent: number | null = null;
  /** Why the download started here failed. */
  private downloadError = "";

  constructor(
    private readonly api: VoiceSetupApi,
    private readonly changed: () => void,
    private readonly chose: (source: VoiceSource) => void,
    private readonly locale: UiLocale,
  ) {
    api.watchDownload((at) => {
      if (at !== null) return this.drawDownload(Math.floor((at.done * 100) / at.total));
      this.percent = null;
      void this.checkModels();
    });
  }

  private get text(): UiText["voiceSetup"] {
    return textIn(this.locale).voiceSetup;
  }

  /** Checks again for this provider; `null` needs nothing from here. */
  show(source: CloudSource | null): void {
    this.selection++;
    this.source = source;
    setShown(this.modelsItem, source?.id !== "gpt-live"); // `scripts/start.sh --gpt-live` gets what it uses
    this.key = null;
    this.downloadError = "";
    this.drawKey("");
    if (this.source === null) return;
    void this.checkKey();
    if (this.percent === null) void this.checkModels();
  }

  /** `false` once one thing is known to be missing, `null` while a check is out or failed. */
  get ready(): boolean | null {
    const gaps = this.source === null ? [] : this.gaps();
    return gaps.includes(true) ? false : gaps.includes(null) ? null : true;
  }

  /** Whether the key was looked for and not found. */
  get keyMissing(): boolean {
    return known(this.key)?.state === "missing";
  }

  /** Whether voice may use the picked provider's key, whatever the models are. */
  get keyReady(): boolean {
    const key = known(this.key);
    return key !== null && key.state === "ready" && !key.demo;
  }

  /** Whether the key, and whether the models, are still to be set up; `null` where that is not known. */
  private gaps(): (boolean | null)[] {
    const [key, models] = [known(this.key), known(this.models)];
    const keyGap = key && (key.state !== "ready" || key.demo);
    return this.source?.id === "gpt-live" ? [keyGap] : [keyGap, models && (models.missingBytes !== 0 || models.problem !== null)];
  }

  private async checkKey(): Promise<void> {
    const { source: asked, selection } = this;
    if (asked === null) return;
    const looked = Promise.all([
      this.api.key(asked.id as VoiceSource, false),
      asked.id === "qwen" ? this.api.workspace() : null,
      asked.id === "asr-chat" ? this.api.chatServer() : null,
    ]);
    const key = await looked.then(([is, workspace, chat]) => ({ is, workspace, chat }), (error: unknown) => ({ failed: reasonOf(error, this.locale) }));
    if (this.selection !== selection) return;
    this.key = key;
    this.workspace = "workspace" in key ? key.workspace : null;
    this.chat = "chat" in key ? key.chat : null;
    this.drawKey("");
  }

  private async checkModels(): Promise<void> {
    this.models = await this.api.models().then((is) => ({ is }), (failure: unknown) => ({ failed: reasonOf(failure, this.locale) }));
    if (known(this.models)?.missingBytes === 0) this.downloadError = "";
    this.drawModels();
  }

  private drawTitle(): void {
    const left = this.gaps().filter((gap) => gap === true).length;
    const checking = this.key === null || (this.models === null && !this.modelsItem.hidden);
    const { text } = this;
    setText(this.title, checking ? text.checking : left > 0 ? counted(text.left, left, this.locale) : this.ready === null ? text.unknown : text.ready);
    this.changed();
  }

  private drawKey(error: string): void {
    this.keyItem.replaceChildren(...this.keyParts(), ...alert(error));
    this.drawTitle();
  }

  private keyParts(): (HTMLElement | string)[] {
    if (this.source === null || this.key === null) return [];
    if ("failed" in this.key) return [this.key.failed];
    const { state, variables, demo } = this.key.is;
    const { id, keyName } = this.source;
    const { text } = this;
    if (demo) return [text.demo];
    if (id === "asr-chat") return this.chatServer(state);
    if (state === "ready") return [fill(text.keyAdded, { keyName }), action(text.changeKey, () => this.keyItem.replaceChildren(...this.keyFields([])))];
    if (state === "found") {
      return [fill(text.keyFound, { variables: variables.join(", "), keyName }), action(text.useKey, () => void this.changeKey(() => this.choose(id as VoiceSource)))];
    }
    return this.keyFields(variables);
  }

  /** Show the saved chat server or offer to replace the environment settings. */
  private chatServer(state: VoiceKey["state"]): (HTMLElement | string)[] {
    if (state === "missing") return this.chatFields(false);
    const edit = action(this.text.chat.edit, () => {
      this.keyItem.replaceChildren(...this.chatFields(true));
      this.changed();
    });
    const destination = this.chat ? [el("span", { class: "chat-destination" }, [this.chat.address, " · ", this.chat.model || "deepseek-flash"])] : [];
    if (state === "ready") return [this.text.serverReady, ...destination, edit];
    return [this.text.serverFound, ...destination, action(this.text.useServer, () => void this.changeKey(() => this.choose("asr-chat"))), edit];
  }

  get editingChat(): boolean {
    return this.source?.id === "asr-chat" && this.keyItem.querySelector("input") !== null;
  }

  private chatFields(canCancel: boolean): HTMLElement[] {
    const text = this.text.chat;
    const field = (label: string, type = "text") => el("input", {
      type, spellcheck: "false", autocomplete: "off", "aria-label": label, placeholder: label,
    });
    const address = field(text.address);
    const model = field(text.model);
    const key = field(text.key, "password");
    address.value = this.chat?.address ?? "";
    model.value = this.chat?.model ?? "";
    const hint = el("span");
    const serverChanged = (): void => {
      key.value = "";
      setText(hint, address.value.trim() === this.chat?.address ? text.keep : text.needed);
    };
    address.addEventListener("input", serverChanged);
    serverChanged();
    const error = el("p", { class: "voice-error", role: "alert" });
    const save = async (reset: boolean): Promise<void> => {
      const pasted = reset ? "" : key.value.trim();
      key.value = "";
      const base = address.value.trim();
      if (!reset) {
        const messages = textIn(this.locale).core.voice;
        let url: URL;
        try {
          url = new URL(base);
        } catch {
          return setText(error, messages.chatAddress);
        }
        if (!["http:", "https:"].includes(url.protocol) || url.username || url.password || /[?#]/.test(base)) {
          return setText(error, messages.chatAddress);
        }
        if (!model.value.trim() && url.hostname !== "api.deepseek.com") return setText(error, messages.chatModel);
      }
      const problem = await this.change(() => reset
        ? this.api.saveChatServer("", "", "")
        : this.choose("asr-chat", () => this.api.saveChatServer(base, model.value.trim(), pasted)));
      setText(error, problem);
    };
    return [
      el("span", {}, [text.about]), address, model, hint, key,
      action(known(this.key)?.state === "ready" ? text.update : text.save, () => void save(false)),
      ...(this.chat ? [action(text.reset, () => void save(true))] : []),
      ...(canCancel ? [action(text.cancel, () => this.drawKey(""))] : []), error,
    ];
  }

  /** The boxes for the picked voice's key, and for Qwen its workspace. `missing` names the variables not found. */
  private keyFields(missing: string[]): (HTMLElement | string)[] {
    const { id, keyName } = this.source as CloudSource;
    if (id === "qwen") return workspaceFields(this.workspace, missing.includes(QWEN_KEY), this.text.save, this.locale,
      (workspace, pasted) => this.change(() => this.keepWorkspace(workspace, pasted)));
    const variable = KEY_VARIABLES[id as keyof typeof KEY_VARIABLES];
    const provider = PROVIDER_LIST.find(({ keyVariable }) => keyVariable === variable) as ProviderInfo;
    return this.keyField(id as VoiceSource, variable, keyName, provider);
  }

  /** The workspace is saved first: the core checks it, and a refused one stores no key. */
  private async keepWorkspace(workspace: QwenWorkspace, pasted: string): Promise<void> {
    await this.api.saveWorkspace(workspace);
    await this.choose("qwen", async () => void (pasted !== "" && (await this.api.storeKey(QWEN_KEY, pasted))));
  }

  private keyField(source: VoiceSource, variable: string, keyName: string, provider: ProviderInfo): (HTMLElement | string)[] {
    const { text } = this;
    const input = el("input", { type: "password", spellcheck: "false", autocomplete: "off", "aria-label": fill(text.keyLabel, { keyName }), placeholder: fill(text.pasteKey, { keyName }) });
    const save = (): void => {
      const key = input.value.trim();
      if (key === "") return input.focus();
      void this.changeKey(() => this.choose(source, () => this.api.storeKey(variable, key)));
    };
    input.addEventListener("keydown", (event) => {
      if (event.key === "Enter") save();
    });
    const problem = el("p", { class: "voice-error", role: "alert" });
    return [el("span", {}, this.keyNeeded(keyName, provider, problem)), input, action(text.saveKey, save), problem];
  }

  /** That the voice needs this key, with a link to the page that gives one out. `problem` says why that did not open. */
  private keyNeeded(keyName: string, { id, keyPage }: ProviderInfo, problem: HTMLElement): (HTMLElement | string)[] {
    const { text } = this;
    if (keyPage === null) return [fill(text.needsKey, { keyName })];
    const page = el("button", { type: "button", class: "inline-link" }, [keyPage]);
    page.addEventListener("click", () => {
      setText(problem, "");
      this.api.openKeyPage(id).catch((failure: unknown) => setText(problem, reasonOf(failure, this.locale)));
    });
    return fillParts(fill(text.needsKeyFrom, { keyName, page: "{page}" }), { page });
  }

  /** Stores what the voice needs and picks it. For the voice in use already this is no new pick, so it ends no stop. */
  private async choose(source: VoiceSource, store = async (): Promise<void> => {}): Promise<void> {
    const { selection } = this;
    const inUse = (await this.api.chosen()) === source; // asked first: a stored key can make Gemini the voice by itself
    await store();
    // Keep the saved settings but never override a more recent pick or undo its stop.
    if (selection !== this.selection || this.source?.id !== source) return;
    if (!inUse) await this.api.choose(source);
    if (selection === this.selection) this.chose(source);
  }

  private async changeKey(make: () => Promise<void>): Promise<void> {
    const refused = await this.change(make);
    if (refused !== "") this.drawKey(refused);
  }

  /** Makes one change to the key, its boxes off meanwhile, and shows what is true after. Returns why it was refused,
   *  or "", also when another voice was picked meanwhile. */
  private async change(make: () => Promise<void>): Promise<string> {
    const { selection } = this;
    const boxes = [...this.keyItem.querySelectorAll<HTMLButtonElement | HTMLInputElement | HTMLSelectElement>("button, input, select")];
    for (const box of boxes) box.disabled = true;
    try {
      await make();
    } catch (error) {
      for (const box of boxes) box.disabled = false;
      return this.selection === selection ? reasonOf(error, this.locale) : "";
    }
    if (this.selection === selection) await this.checkKey();
    return "";
  }

  private drawModels(): void {
    this.modelsItem.replaceChildren(...this.modelsParts(), ...alert(this.downloadError));
    this.drawTitle();
  }

  private modelsParts(): (HTMLElement | string)[] {
    if (this.percent !== null) return [fill(this.text.downloading, { percent: this.percent })];
    if (this.models === null) return [];
    if ("failed" in this.models) return [this.models.failed];
    const { missingBytes, problem } = this.models.is;
    if (problem !== null) return [wordsOf(problem, this.locale)];
    if (missingBytes === 0) return [this.text.modelsHere];
    const size = Math.round(missingBytes / 1e6);
    return [fill(this.text.needsModels, { size }), action(this.text.download, () => void this.download())];
  }

  private async download(): Promise<void> {
    this.drawDownload(0);
    try {
      await this.api.download();
    } catch (error) {
      this.percent = null;
      this.downloadError = reasonOf(error, this.locale);
      this.drawModels();
    }
  }

  private drawDownload(percent: number): void {
    this.percent = percent;
    this.downloadError = "";
    this.drawModels();
  }
}

const alert = (error: string): HTMLElement[] => (error === "" ? [] : [el("p", { class: "voice-error", role: "alert" }, [error])]);
