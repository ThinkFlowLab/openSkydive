// The Voice page: which voice the person talks through, what it needs, when it listens and which pictures it gets.
import type { VoiceEar, VoiceProvider } from "../core/protocol";
import type { VoiceKeeper } from "../ui/controller";
import { el, setShown, setText } from "../ui/dom";
import { CLOUD_SOURCES, pictureHints, reasonOf, speechGoes, VoiceChecklist, type CloudSource, type VoiceSetupApi, type VoiceSource } from "../ui/voiceChecklist";
import type { Settings } from "./api";

export interface VoicePaneDeps {
  zh?: boolean;
  ru?: boolean;
  setup: VoiceSetupApi;
  keeper: VoiceKeeper;
  /** Whether a voice can start as the bar opens on this system. */
  startsWithBar: boolean;
  /** Where dictation is turned into text, or why there is none. */
  dictation: string;
}

type VoiceSettings = Pick<Settings, "voiceOn" | "voicePictures" | "privateMode">;

const SOURCES: VoiceSource[] = ["dictation", "gemini", "openai", "openrouter", "qwen", "gpt-live", "asr-chat"];
/** The voices the bridge can open a session with just to see whether it opens (`voice_check.NAMES`). */
const TESTED: VoiceSource[] = ["gemini", "openai", "openrouter", "qwen"];
const speechGoesRu = ({ sends, maker }: CloudSource): string => `${sends === "Speech" ? "Речь" : "Текст вашей речи"} уходит в ${maker}`;
const billingRu = (source: CloudSource): string => ({
  gemini: "Слушает при каждом открытии панели, пока не выключите или не выберете Диктовку. Расход по вашему ключу Gemini. Скажите поверх ответа, чтобы прервать.",
  openai: "Если оставить включённым, слушает при каждом открытии панели. Расход по вашему ключу OpenAI. Скажите поверх ответа, чтобы прервать.",
  openrouter: "Если оставить включённым, слушает при каждом открытии панели. Расход по вашему ключу OpenRouter. Скажите поверх ответа, чтобы прервать.",
  qwen: "Если оставить включённым, слушает при каждом открытии панели. Расход по вашему ключу DashScope. Скажите поверх ответа, чтобы прервать. Задачи без звука недоступны.",
  "gpt-live": "Разговор: не управляет компьютером и останавливает воспроизведение и задачу, когда вы говорите. Панель спрашивает перед каждой сессией. Тариф по времени, до 60 секунд на сессию: $0.05/мин за аудио или $0.07/мин с видео.",
  "asr-chat": "Ваша речь превращается в текст на этом компьютере. Он запускает, меняет и останавливает задачи, но не отвечает на вопросы; шаги подтверждаются нажатием.",
}[source.id] ?? "");
const BUSY_RU = "Голос включён или идёт задача. Остановите его на панели, чтобы менять эту страницу.";
const BUSY = "Voice is on or a task runs. Stop it in the panel to change this page.";
const PRIVATE = "Cloud voice is off in Private mode.";

/** A tick box in a row of its own, and the line under it. */
class Tick {
  readonly box: HTMLInputElement;
  readonly row: HTMLElement;
  private readonly hint = el("span", { class: "hint" });

  constructor(name: string, label: string, ticked: () => void) {
    this.box = el("input", { type: "checkbox", name });
    this.row = el("label", { class: "field-row" }, [el("span", { class: "label" }, [label]), this.box, this.hint]);
    this.box.addEventListener("change", ticked);
  }

  draw(checked: boolean, disabled: boolean, hint: string): void {
    this.box.checked = checked;
    this.box.disabled = disabled;
    setText(this.hint, hint);
  }
}

/** One session opened and closed on a click, and how that ended. */
class ConnectionTest {
  private readonly said = el("p", { role: "status" });
  private readonly button = el("button", { type: "button", class: "btn" }, ["Test connection"]);
  readonly node = el("div", { "data-part": "voice-check" }, [
    this.button, this.said, el("p", { class: "hint" }, ["The test opens a connection and closes it. It sends no sound."]),
  ]);
  /** The test that runs, by what `forget` makes stale; null when none does. */
  private running: object | null = null;

  constructor(private readonly check: VoiceSetupApi["check"], private readonly source: () => VoiceSource, private readonly changed: () => void) {
    this.button.addEventListener("click", () => void this.run());
  }

  draw(usable: boolean): void {
    this.button.disabled = !usable || this.running !== null;
  }

  /** Another voice or key: what is known of the last one says nothing about it. */
  forget(): void {
    this.running = null;
    this.say("hint", "");
  }

  private async run(): Promise<void> {
    const mine = (this.running = {});
    this.say("hint", "Connecting…");
    this.changed();
    const problem = await this.check(this.source()).then(() => null, reasonOf);
    if (this.running !== mine) return;
    this.running = null;
    if (problem === null) this.say("ok", "Connected. The connection is closed again.");
    else this.say("warn", problem);
    this.changed();
  }

  private say(kind: string, words: string): void {
    this.said.className = kind;
    setText(this.said, words);
  }
}

/** Made once for the window, so what was typed stays while another page is open. */
export class VoicePane {
  readonly node: HTMLElement;
  private readonly list = el("select", { name: "voiceSource" });
  private readonly goes = el("span", { class: "hint", "data-part": "voice-goes" });
  private readonly locked = el("p", { class: "warn", role: "status", "data-part": "voice-locked" });
  private readonly unsaved = el("p", { class: "alert", role: "alert", "data-part": "voice-unsaved" });
  private readonly checklist: VoiceChecklist;
  private readonly test: ConnectionTest;
  private readonly listens: Tick;
  private readonly task: Tick;
  private readonly idle: Tick;
  private readonly cloud: HTMLElement;
  private readonly fields: HTMLFieldSetElement;
  private now: VoiceSettings = { voiceOn: null, voicePictures: {}, privateMode: false };
  /** The voice in use as last read or saved here; null until it was read. */
  private saved: VoiceSource | null = null;
  private isBusy = false;
  /** How often the person picked: an answer asked for before a pick does not undo it. */
  private picks = 0;

  constructor(private readonly deps: VoicePaneDeps) {
    const dictation = deps.zh ? "系统听写" : deps.ru ? "Диктовка" : "Dictation";
    this.listens = new Tick("voiceOn", deps.ru ? "Слушать при открытии панели" : "Listen when the bar opens", () => this.keepListening());
    this.task = new Tick("pictureTask", deps.ru ? "Показывать окно задачи" : "Show the task's window", () => this.keepPictures());
    this.idle = new Tick("pictureIdle", deps.ru ? "Показывать мой экран, когда задачи нет" : "Show my screen when no task runs", () => this.keepPictures());
    this.list.replaceChildren(...SOURCES.map((id) =>
      el("option", { value: id }, [id === "dictation" ? dictation : CLOUD_SOURCES[id].label])));
    this.checklist = new VoiceChecklist(deps.setup, () => this.redraw(), (source) => {
      this.saved = source;
      this.test.forget();
      this.redraw();
    }, deps.zh, deps.ru);
    this.test = new ConnectionTest((source) => deps.setup.check(source), () => this.picked, () => this.redraw());
    this.cloud = el("div", { "data-part": "voice-cloud" }, [
      this.checklist.node, this.test.node, this.listens.row, el("h3", {}, [deps.zh ? "画面共享" : deps.ru ? "Показ экрана" : "Pictures"]), this.task.row, this.idle.row,
    ]);
    this.fields = el("fieldset", {}, [
      el("label", { class: "field-row" }, [el("span", { class: "label" }, [deps.zh ? "语音方式" : deps.ru ? "Как говорить" : "Talk through"]), this.list, this.goes]),
      this.unsaved, this.cloud,
    ]);
    this.node = el("div", { class: "voice-page" }, [this.locked, this.fields]);
    this.list.addEventListener("change", () => void this.pick());
    this.redraw();
  }

  /** Looks again at what is set up, as the page opens, unless something typed there waits to be saved. */
  open(): void {
    this.test.forget();
    this.redraw();
    const typed = [...this.checklist.node.querySelectorAll("input")].some(({ value }) => value !== "");
    if (!typed) this.checklist.show(this.source);
  }

  draw(now: VoiceSettings): void {
    this.now = now;
    this.redraw();
    void this.follow();
  }

  /** While a voice is on or a task runs, nothing here changes under it. */
  busy(on: boolean): void {
    this.isBusy = on;
    this.redraw();
  }

  private get picked(): VoiceSource {
    return this.list.value as VoiceSource;
  }

  /** The picked cloud voice; null for dictation. */
  private get source(): CloudSource | null {
    return this.picked === "dictation" ? null : CLOUD_SOURCES[this.picked];
  }

  /** The list moves to a voice saved elsewhere. An unfinished pick stays while the saved one is the same. */
  private async follow(): Promise<void> {
    const { picks } = this;
    const kept = await this.deps.setup.chosen().catch(() => this.saved);
    if (picks !== this.picks || kept === null || kept === this.saved) return;
    this.saved = kept;
    if (this.picked !== kept) {
      this.list.value = kept;
      this.test.forget();
      this.checklist.show(this.source);
    }
    this.redraw();
  }

  private async pick(): Promise<void> {
    const { picked } = this;
    this.picks++;
    setText(this.unsaved, "");
    this.test.forget();
    this.checklist.show(this.source);
    this.redraw();
    await this.keep(async () => {
      if (picked !== "dictation" && (await this.deps.setup.key(picked)).state !== "ready") return; // the checklist asks first
      if (this.picked !== picked) return;
      await this.deps.setup.choose(picked);
      this.saved = picked;
      this.redraw();
    });
  }

  private keepListening(): void {
    const on = this.listens.box.checked;
    void this.keep(() => this.deps.keeper.on(on ? (this.picked as VoiceEar) : null));
  }

  private keepPictures(): void {
    const pictures = { task: this.task.box.checked, idle: this.idle.box.checked };
    void this.keep(() => this.deps.keeper.pictures(this.picked as VoiceProvider, pictures));
  }

  /** Saves one change. A refused one is said, and the page shows what is saved. */
  private async keep(save: () => Promise<void>): Promise<void> {
    setText(this.unsaved, "");
    try {
      await save();
    } catch (error) {
      setText(this.unsaved, `Your choice was not saved: ${reasonOf(error)}`);
      this.redraw();
    }
  }

  private redraw(): void {
    const { source } = this;
    const why = this.now.privateMode ? (this.deps.zh ? "隐私模式下已关闭云端语音。" : this.deps.ru ? "В приватном режиме облачный голос выключен." : PRIVATE)
      : this.isBusy ? (this.deps.zh ? "请先在面板中停止语音或任务，再修改设置。" : this.deps.ru ? BUSY_RU : BUSY) : "";
    setText(this.locked, why);
    this.fields.disabled = why !== "";
    setShown(this.cloud, source !== null);
    if (source === null) return setText(this.goes, this.deps.dictation);
    const inUse = this.saved === source.id;
    setText(this.goes, this.deps.ru ? `${speechGoesRu(source)}. ${inUse ? billingRu(source) : "Пока не используется: завершите настройку ниже."}` : `${speechGoes(source)}. ${inUse ? source.billing : "Not in use yet: finish the setup below."}`);
    setShown(this.test.node, TESTED.includes(source.id));
    this.test.draw(inUse && this.checklist.keyReady);
    // GPT-Live asks before each session.
    setShown(this.listens.row, this.deps.startsWithBar && source.id !== "gpt-live");
    this.drawListening(source, inUse);
    this.drawPictures(source);
  }

  private drawListening({ id }: CloudSource, inUse: boolean): void {
    const { voiceOn } = this.now;
    const usable = inUse && this.checklist.ready === true;
    const on = voiceOn === null ? id === "gemini" : voiceOn;
    this.listens.draw(inUse && on, !usable, this.deps.ru
      ? (usable ? "Включает голос при каждом открытии панели. Включение и выключение голоса на панели тоже меняет это." : "Сначала завершите настройку выше.")
      : (usable ? "Starts the voice each time you open the bar. Turning the voice on or off in the panel changes this too." : "Finish the setup above first."));
  }

  private drawPictures(source: CloudSource): void {
    const hints = pictureHints(source);
    const { task, idle } = { task: false, idle: false, ...this.now.voicePictures[source.id] };
    this.task.draw(task, false, hints.task);
    this.idle.draw(idle, false, hints.idle);
  }
}
