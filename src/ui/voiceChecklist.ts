import type { VoiceProvider, VoiceSource } from "../core/protocol";
import { PROVIDER_LIST, type ProviderInfo } from "../core/providers";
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
  problem: string | null;
}

/** What setting up cloud voice needs from the core. Every call rejects with a message a person can read. */
export interface VoiceSetupApi {
  /** The voice in use: the one the person picked, or the one their keys decide. */
  chosen(): Promise<VoiceSource>;
  key(source: VoiceSource): Promise<VoiceKey>;
  /** Keeps the voice, and with it the consent to use its key. It turns nothing on now. */
  choose(source: VoiceSource): Promise<void>;
  /** Saves dictation for a person who picked no voice, so that a key they give changes nothing. It ends no stop. */
  keepDictation(): Promise<void>;
  /** Keeps the key in the system keychain. It is never written to a file. */
  storeKey(variable: string, key: string): Promise<void>;
  /** The Qwen workspace saved in Settings, or null while the shell's variables decide. */
  workspace(): Promise<QwenWorkspace | null>;
  saveWorkspace(workspace: QwenWorkspace): Promise<void>;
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
  label: string;
  note: string;
  /** What leaves this computer when the person speaks. */
  sends: "Speech" | "The text of your speech";
  /** Who receives it. */
  maker: string;
  /** Whose key pays; empty for a server the person set up, which may be on this computer. */
  keyName: string;
  billing: string;
}

/** In the order the list shows them. */
export const CLOUD_SOURCES: Record<VoiceProvider, CloudSource> = {
  gemini: { id: "gemini", label: "Gemini", note: "", sends: "Speech", maker: "Gemini", keyName: "Gemini", billing: "It listens whenever you open the bar, unless you turn it off or pick Dictation. Billed to your Gemini key. Speak over a reply to interrupt." },
  openai: { id: "openai", label: "GPT Realtime", note: "", sends: "Speech", maker: "OpenAI", keyName: "OpenAI", billing: "Left on, it listens whenever you open the bar. Billed to your OpenAI key. Speak over a reply to interrupt." },
  openrouter: { id: "openrouter", label: "OpenRouter", note: "GPT Realtime", sends: "Speech", maker: "OpenRouter and OpenAI", keyName: "OpenRouter", billing: "Left on, it listens whenever you open the bar. Billed to your OpenRouter key. Speak over a reply to interrupt." },
  qwen: { id: "qwen", label: "Qwen", note: "Voice only", sends: "Speech", maker: "Qwen", keyName: "DashScope", billing: "Left on, it listens whenever you open the bar. Billed to your DashScope key. Speak over a reply to interrupt. Silent screen tasks are unavailable." },
  "gpt-live": { id: "gpt-live", label: "GPT-Live-1.2", note: "Preview", sends: "Speech", maker: "OpenAI", keyName: "OpenAI", billing: "A conversation: it cannot control your desktop, and stops playback and pauses a running task when you speak. The panel asks before each session. Billed by time, up to 60 seconds per session: $0.05/min for audio or $0.07/min with video." },
  "asr-chat": { id: "asr-chat", label: "Local ASR + Chat", note: "No replies", sends: "The text of your speech", maker: "your chat server", keyName: "", billing: "Your speech becomes text on this computer. It starts, changes and stops tasks, but does not answer questions, and steps are approved by clicking." },
};

/** What leaves this computer when the person speaks, and where it goes. */
export const speechGoes = ({ sends, maker }: CloudSource): string => `${sends} goes to ${maker}`;
export const billedTo = ({ keyName }: CloudSource): string => (keyName === "" ? "" : `, billed to your ${keyName} key`);

/** What each picture choice sends, and when. */
export function pictureHints({ id, maker }: CloudSource): { task: string; idle: string } {
  if (id !== "gpt-live") {
    const each = (when: string, picture: string): string => `With each sentence you say while ${when}, one ${picture} goes to ${maker}.`;
    return { task: each("a task runs", "small picture of the task's window"), idle: each("no task runs", "picture of your whole screen") };
  }
  const stream = (when: string, what: string): string => `While ${when}, send ${maker} up to 1 frame per second of ${what}.`;
  return { task: stream("a task runs", "the task’s window"), idle: stream("no task runs", "your whole screen") };
}

export const reasonOf = (error: unknown): string => (error instanceof Error ? error.message : String(error));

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
const REGIONS: [QwenWorkspace["region"] | "", string][] = [["", "Pick a region…"], ["cn-beijing", "China (Beijing)"], ["ap-southeast-1", "Singapore"]];

/** What the workspace form still lacks, in words; "" when it can be saved. */
const workspaceGap = (lacksKey: boolean, region: string): string => (lacksKey ? "Paste your DashScope key." : region === "" ? "Pick a region." : "");

export function workspaceFields(
  current: QwenWorkspace | null, needsKey: boolean, label: string,
  submit: (workspace: QwenWorkspace, pasted: string) => Promise<string>,
  useEnvironment?: (pasted: string) => Promise<string>,
): HTMLElement[] {
  const key = el("input", { type: "password", spellcheck: "false", autocomplete: "off", "aria-label": "DashScope key", placeholder: needsKey ? "Paste your DashScope key" : "Key found. Paste a new one to replace it" });
  const region = el("select", { "aria-label": "Region" }, REGIONS.map(([value, label]) => el("option", { value }, [label])));
  const id = el("input", { type: "text", spellcheck: "false", autocomplete: "off", "aria-label": "Workspace ID", placeholder: "Workspace ID" });
  const error = el("p", { class: "voice-error", role: "alert" });
  if (useEnvironment) {
    region.add(new Option("Use workspace from environment", "env"), 0);
    region.value = "env";
    id.hidden = true;
    region.addEventListener("change", () => { id.hidden = region.value === "env"; });
  }
  if (current !== null) [region.value, id.value] = [current.region, current.id];
  const save = async (): Promise<void> => {
    const pasted = key.value.trim();
    const gap = workspaceGap(needsKey && pasted === "", region.value);
    const workspace = { region: region.value as QwenWorkspace["region"], id: id.value.trim() };
    const problem = gap || await (useEnvironment && region.value === "env" ? useEnvironment(pasted) : submit(workspace, pasted));
    setText(error, problem);
    if (!problem) key.value = "";
  };
  return [
    el("span", {}, ["Qwen tasks and voice share this workspace. The key is kept in the system keychain. A key set in your shell wins over it."]),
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
  private key: Checked<VoiceKey> = null;
  private workspace: QwenWorkspace | null = null;
  private models: Checked<VoiceModels> = null;
  /** How much of the download is done, from 0 to 100, or null when none goes on. */
  private percent: number | null = null;
  /** Why the download started here failed. */
  private downloadError = "";

  constructor(
    private readonly api: VoiceSetupApi,
    private readonly changed: () => void,
    private readonly chose: (source: VoiceSource) => void,
    private readonly zh = false,
    private readonly ru = false,
  ) {
    api.watchDownload((at) => {
      if (at !== null) return this.drawDownload(Math.floor((at.done * 100) / at.total));
      this.percent = null;
      void this.checkModels();
    });
  }

  /** Checks again for this provider; `null` needs nothing from here. */
  show(source: CloudSource | null): void {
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
    const asked = this.source;
    if (asked === null) return;
    const looked = Promise.all([this.api.key(asked.id as VoiceSource), asked.id === "qwen" ? this.api.workspace() : null]);
    const key = await looked.then(([is, workspace]) => ({ is, workspace }), (error: unknown) => ({ failed: reasonOf(error) }));
    if (this.source !== asked) return;
    this.key = key;
    this.workspace = "workspace" in key ? key.workspace : null;
    this.drawKey("");
  }

  private async checkModels(): Promise<void> {
    this.models = await this.api.models().then((is) => ({ is }), (failure: unknown) => ({ failed: reasonOf(failure) }));
    if (known(this.models)?.missingBytes === 0) this.downloadError = "";
    this.drawModels();
  }

  private drawTitle(): void {
    const left = this.gaps().filter((gap) => gap === true).length;
    const checking = this.key === null || (this.models === null && !this.modelsItem.hidden);
    if (this.zh) {
      setText(this.title, checking ? "正在检查云端语音配置…" : left > 0 ? `云端语音未开启，还需配置 ${left} 项`
        : this.ready === null ? "无法完成云端语音检查" : "云端语音已就绪");
    } else if (this.ru) setText(this.title, checking ? "Проверяю, что нужно облачному голосу"
      : left > 0 ? `Облачный голос выключен. Осталось настроить: ${left}`
      : this.ready === null ? "Не удалось проверить всё, что нужно облачному голосу" : "Облачный голос готов");
    else setText(this.title, checking ? "Checking what cloud voice needs"
      : left > 0 ? `Cloud voice is off. ${left} ${left === 1 ? "thing" : "things"} left to set up`
      : this.ready === null ? "Couldn't check all that cloud voice needs" : "Cloud voice is ready");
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
    if (demo) return [this.zh ? "演示模式不支持云端语音，请到设置中的模型页切换模型。" : this.ru ? "С демо-моделью облачный голос не работает. Выберите другую в Настройки → Модели." : "Cloud voice does not work with the Demo model. Pick another in Settings → Models."];
    if (id === "asr-chat") return this.chatServer(state);
    if (state === "ready") return [this.zh ? `已配置 ${keyName} 密钥` : this.ru ? `Ключ ${keyName} добавлен` : `${keyName} key added`, action(this.zh ? "更换" : this.ru ? "Заменить" : "Change", () => this.keyItem.replaceChildren(...this.keyFields([])))];
    if (state === "found") {
      return [this.zh ? `本机已检测到 ${variables.join(", ")}，使用时由 ${keyName} 账户付费。` : this.ru ? `На этом компьютере найдены ${variables.join(", ")}. Расход идёт с вашего аккаунта ${keyName}.` : `Found ${variables.join(", ")} on this computer. Your ${keyName} account is billed for its use.`,
        action(this.zh ? "使用此密钥" : this.ru ? "Использовать этот ключ" : "Use this key", () => void this.changeKey(() => this.choose(id as VoiceSource)))];
    }
    return this.keyFields(variables);
  }

  /** The chat server is set up by environment variables alone. */
  private chatServer(state: VoiceKey["state"]): (HTMLElement | string)[] {
    if (state === "ready") return ["Your chat server is set up"];
    if (state === "missing") return ["Set your chat server up with the OPENSKYDIVE_LIVE variables in docs/live-voice.md, then start openSkydive again."];
    return ["Found your chat server's variables on this computer.", action("Use this server", () => void this.changeKey(() => this.choose("asr-chat")))];
  }

  /** The boxes for the picked voice's key, and for Qwen its workspace. `missing` names the variables not found. */
  private keyFields(missing: string[]): (HTMLElement | string)[] {
    const { id, keyName } = this.source as CloudSource;
    if (id === "qwen") return workspaceFields(this.workspace, missing.includes(QWEN_KEY), this.zh ? "保存" : this.ru ? "Сохранить" : "Save",
      (workspace, pasted) => this.change(() => this.keepWorkspace(workspace, pasted)));
    const variable = KEY_VARIABLES[id as keyof typeof KEY_VARIABLES];
    const provider = PROVIDER_LIST.find(({ keyVariable }) => keyVariable === variable) as ProviderInfo;
    return this.keyField(id as VoiceSource, variable, keyName, provider.keyPage);
  }

  /** The workspace is saved first: the core checks it, and a refused one stores no key. */
  private async keepWorkspace(workspace: QwenWorkspace, pasted: string): Promise<void> {
    await this.api.saveWorkspace(workspace);
    await this.choose("qwen", async () => void (pasted !== "" && (await this.api.storeKey(QWEN_KEY, pasted))));
  }

  private keyField(source: VoiceSource, variable: string, keyName: string, page: string | null): (HTMLElement | string)[] {
    const input = el("input", { type: "password", spellcheck: "false", autocomplete: "off", "aria-label": `${keyName} key`, placeholder: this.zh ? `粘贴 ${keyName} 密钥` : this.ru ? `Вставьте ключ ${keyName}` : `Paste your ${keyName} key` });
    const save = (): void => {
      const key = input.value.trim();
      if (key === "") return input.focus();
      void this.changeKey(() => this.choose(source, () => this.api.storeKey(variable, key)));
    };
    input.addEventListener("keydown", (event) => {
      if (event.key === "Enter") save();
    });
    if (this.zh) return [`请填写 ${keyName} 密钥。${page ? "申请地址为 " + page + "。" : ""}密钥保存在系统钥匙串中，环境变量优先。`, input, action("保存密钥", save)];
    if (this.ru) return [`Нужен ключ ${keyName}.${page === null ? "" : ` Получите на ${page}.`} Хранится в системном хранилище ключей; переменная из оболочки важнее.`, input, action("Сохранить ключ", save)];
    return [`Needs your ${keyName} key.${page === null ? "" : ` Get one at ${page}.`} It is kept in the system keychain. A key set in your shell wins over it.`, input, action("Save key", save)];
  }

  /** Stores what the voice needs and picks it. For the voice in use already this is no new pick, so it ends no stop. */
  private async choose(source: VoiceSource, store = async (): Promise<void> => {}): Promise<void> {
    const inUse = (await this.api.chosen()) === source; // asked first: a stored key can make Gemini the voice by itself
    await store();
    if (!inUse) await this.api.choose(source);
    this.chose(source);
  }

  private async changeKey(make: () => Promise<void>): Promise<void> {
    const refused = await this.change(make);
    if (refused !== "") this.drawKey(refused);
  }

  /** Makes one change to the key, its boxes off meanwhile, and shows what is true after. Returns why it was refused,
   *  or "", also when another voice was picked meanwhile. */
  private async change(make: () => Promise<void>): Promise<string> {
    const asked = this.source;
    const boxes = [...this.keyItem.querySelectorAll<HTMLButtonElement | HTMLInputElement | HTMLSelectElement>("button, input, select")];
    for (const box of boxes) box.disabled = true;
    try {
      await make();
    } catch (error) {
      for (const box of boxes) box.disabled = false;
      return this.source === asked ? reasonOf(error) : "";
    }
    if (this.source === asked) await this.checkKey();
    return "";
  }

  private drawModels(): void {
    this.modelsItem.replaceChildren(...this.modelsParts(), ...alert(this.downloadError));
    this.drawTitle();
  }

  private modelsParts(): (HTMLElement | string)[] {
    if (this.percent !== null) return [this.zh ? `正在下载语音模型 ${this.percent}%` : this.ru ? `Скачиваю голосовые модели: ${this.percent}%` : `Downloading the speech models: ${this.percent}%`];
    if (this.models === null) return [];
    if ("failed" in this.models) return [this.models.failed];
    const { missingBytes, problem } = this.models.is;
    if (problem !== null) return [problem];
    if (missingBytes === 0) return [this.zh ? "本地语音模型已安装" : this.ru ? "Голосовые модели уже на этом компьютере" : "Speech models are on this computer"];
    const size = Math.round(missingBytes / 1e6);
    return [this.zh ? `需从 GitHub 下载 ${size} MB 本地语音模型，以便离线识别停止指令。` : this.ru ? `Нужны локальные голосовые модели: ${size} МБ с GitHub. Они слышат «stop» без облака.` : `Needs local speech models, ${size} MB from GitHub. They hear “stop” without the cloud.`,
      action(this.zh ? "下载" : this.ru ? "Скачать" : "Download", () => void this.download())];
  }

  private async download(): Promise<void> {
    this.drawDownload(0);
    try {
      await this.api.download();
    } catch (error) {
      this.percent = null;
      this.downloadError = reasonOf(error);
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
