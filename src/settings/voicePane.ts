// The Voice page: which voice the person talks through, what it needs, when it listens and which pictures it gets.
import type { VoiceEar, VoiceProvider } from "../core/protocol";
import { reasonOf } from "../core/said";
import type { VoiceKeeper } from "../ui/controller";
import { el, setShown, setText } from "../ui/dom";
import { CLOUD_SOURCES, pictureHints, speechGoes, VoiceChecklist, voiceName, type CloudSource, type VoiceSetupApi, type VoiceSource } from "../ui/voiceChecklist";
import { fill, textIn, type UiLocale, type UiText } from "../i18n";
import type { Settings } from "./api";

export interface VoicePaneDeps {
  locale: UiLocale;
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
const TESTED: VoiceSource[] = ["gemini", "openai", "openrouter", "qwen", "asr-chat"];

type VoiceText = UiText["settings"]["voice"];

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
  private readonly hint = el("p", { class: "hint" });
  private readonly said = el("p", { role: "status" });
  private readonly button = el("button", { type: "button", class: "btn" });
  readonly node: HTMLElement;
  /** The test that runs, by what `forget` makes stale; null when none does. */
  private running: object | null = null;

  constructor(private readonly check: VoiceSetupApi["check"], private readonly source: () => VoiceSource, private readonly changed: () => void, private readonly text: VoiceText, private readonly locale: UiLocale) {
    this.button.textContent = text.test;
    this.node = el("div", { "data-part": "voice-check" }, [this.button, this.said, this.hint]);
    this.button.addEventListener("click", () => void this.run());
  }

  draw(usable: boolean): void {
    setText(this.hint, this.source() === "asr-chat" ? this.text.aboutChatTest : this.text.aboutTest);
    this.button.disabled = !usable || this.running !== null;
  }

  /** Another voice or key: what is known of the last one says nothing about it. */
  forget(): void {
    this.running = null;
    this.say("hint", "");
  }

  private async run(): Promise<void> {
    const mine = (this.running = {});
    this.say("hint", this.text.connecting);
    this.changed();
    const problem = await this.check(this.source()).then(() => null, (error: unknown) => reasonOf(error, this.locale));
    if (this.running !== mine) return;
    this.running = null;
    if (problem === null) this.say("ok", this.text.connected);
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
  private readonly text: VoiceText;
  private readonly cloud: HTMLElement;
  private readonly fields: HTMLFieldSetElement;
  private now: VoiceSettings = { voiceOn: null, voicePictures: {}, privateMode: false };
  /** The voice in use as last read or saved here; null until it was read. */
  private saved: VoiceSource | null = null;
  private isBusy = false;
  /** How often the person picked: an answer asked for before a pick does not undo it. */
  private picks = 0;

  constructor(private readonly deps: VoicePaneDeps) {
    this.text = textIn(deps.locale).settings.voice;
    this.idle = new Tick("pictureIdle", this.text.showScreen, () => this.keepPictures());
    this.task = new Tick("pictureTask", this.text.showTask, () => this.keepPictures());
    this.listens = new Tick("voiceOn", this.text.listens, () => this.keepListening());
    const dictation = textIn(deps.locale).dictation.label;
    this.list.replaceChildren(...SOURCES.map((id) =>
      el("option", { value: id }, [id === "dictation" ? dictation : voiceName(CLOUD_SOURCES[id], deps.locale)])));
    this.checklist = new VoiceChecklist(deps.setup, () => this.redraw(), (source) => {
      this.saved = source;
      this.test.forget();
      this.redraw();
    }, deps.locale);
    this.test = new ConnectionTest((source) => deps.setup.check(source), () => this.picked, () => this.redraw(), this.text, deps.locale);
    this.cloud = el("div", { "data-part": "voice-cloud" }, [
      this.checklist.node, this.test.node, this.listens.row, el("h3", {}, [this.text.pictures]), this.task.row, this.idle.row,
    ]);
    this.fields = el("fieldset", {}, [
      el("label", { class: "field-row" }, [el("span", { class: "label" }, [this.text.talkThrough]), this.list, this.goes]),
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
      if (picked !== "dictation" && !(await this.mayUse(picked))) return; // the checklist asks first
      if (this.picked !== picked) return;
      await this.deps.setup.choose(picked);
      this.saved = picked;
      this.redraw();
    });
  }

  /** Whether voice may use the key of the voice just picked. macOS may ask about it now, after the checklist has looked. */
  private async mayUse(picked: VoiceSource): Promise<boolean> {
    const { state } = await this.deps.setup.key(picked, true);
    if (this.picked === picked && state !== "missing" && this.checklist.keyMissing) this.checklist.show(this.source);
    return state === "ready";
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
      setText(this.unsaved, fill(textIn(this.deps.locale).settings.unsaved, { reason: reasonOf(error, this.deps.locale) }));
      this.redraw();
    }
  }

  private redraw(): void {
    const { source } = this;
    const why = this.now.privateMode ? textIn(this.deps.locale).settings.inUse.cloudOff
      : this.isBusy ? this.text.busy : "";
    setText(this.locked, why);
    this.fields.disabled = why !== "";
    setShown(this.cloud, source !== null);
    if (source === null) return setText(this.goes, this.deps.dictation);
    const inUse = this.saved === source.id;
    setText(this.goes, `${fill(textIn(this.deps.locale).cloudVoice.sentence, { words: speechGoes(source, this.deps.locale) })} ${inUse ? textIn(this.deps.locale).cloudVoice.sources[source.id].billing : this.text.notInUse}`);
    setShown(this.test.node, TESTED.includes(source.id));
    if (this.checklist.editingChat) this.test.forget();
    this.test.draw(inUse && this.checklist.keyReady && !this.checklist.editingChat);
    // GPT-Live asks before each session.
    setShown(this.listens.row, this.deps.startsWithBar && source.id !== "gpt-live");
    this.drawListening(source, inUse);
    this.drawPictures(source);
  }

  private drawListening({ id }: CloudSource, inUse: boolean): void {
    const { voiceOn } = this.now;
    const usable = inUse && this.checklist.ready === true;
    const on = voiceOn === null ? id === "gemini" : voiceOn;
    this.listens.draw(inUse && on, !usable, usable ? this.text.listensHelp : this.text.listensUnready);
  }

  private drawPictures(source: CloudSource): void {
    const hints = pictureHints(source, this.deps.locale);
    const { task, idle } = { task: false, idle: false, ...this.now.voicePictures[source.id] };
    this.task.draw(task, false, hints.task);
    this.idle.draw(idle, false, hints.idle);
  }
}
