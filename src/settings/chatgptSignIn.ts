// The sign-in to a ChatGPT plan, in place of a key. The core keeps it and says how it stands; this page never gets a token.
import { reasonOf } from "../core/said";
import { fill, textIn, type UiLocale } from "../i18n";
import { el, setText } from "../ui/dom";

/** Mirrors `Status` in src-tauri/src/chatgpt.rs. */
export interface PlanStatus {
  signedIn: boolean;
  /** Whether openSkydive may use the plan; null when OpenAI has not said. */
  plan: boolean | null;
  email: string | null;
  /** Whether somebody has signed in here before. */
  known: boolean;
  /** Whether a sign-in waits for the person in the browser. */
  waiting: boolean;
}

export interface PlanModel {
  id: string;
  name: string;
}

export interface ChatGPTApi {
  /** `again`: the person wants it read although they refused the keychain before. */
  status(again: boolean): Promise<PlanStatus>;
  /** Opens the browser and waits for the person; false when it was cancelled. `another`: not the account from before. */
  signIn(another: boolean): Promise<boolean>;
  cancel(): Promise<void>;
  /** Whether OpenAI confirmed it. Here the sign-in is gone in any case. */
  signOut(): Promise<boolean>;
  models(): Promise<PlanModel[]>;
  openUsage(): Promise<void>;
  /** Calls `heard` each time the sign-in changed, in whichever window. Only the last one given is called. */
  watch(heard: () => void): void;
}

export interface PlanPanelOptions {
  locale: UiLocale;
  /** What the button is called that puts the picked model in use. */
  saveLabel: string;
  /** Whether the plan's model is the one saved, and the realtime model that runs the tasks in its place, if any. */
  tasks(): { saved: boolean; live: string | null };
  /** Somebody signed in or out. */
  changed(): void;
  offered(models: PlanModel[]): void;
  /** Called each time the panel was drawn: `ready` may be another. */
  drawn(): void;
}

const OUT: PlanStatus = { signedIn: false, plan: null, email: null, known: false, waiting: false };

/** Where the person signed in for the first time and has not closed the note about it. A page drawn again has a new panel. */
const TO_GREET = new WeakSet<ChatGPTApi>();

export class ChatGPTSignIn {
  private readonly copy;
  private readonly status = el("p", { role: "status", tabindex: "-1" });
  private readonly body = el("div", { class: "chatgpt-sign-in" });
  private readonly error = el("p", { class: "alert", role: "alert" });
  readonly node = el("div", { "data-part": "chatgpt", hidden: "" });
  private now = OUT;
  private busy: "signing in" | "signing out" | null = null;
  /** Whether there is anything to show yet: the status was read, or something was begun. */
  private known = false;
  /** Whether the keychain gave no answer the last time. */
  private unread = false;
  /** Whether the last sign-out was not confirmed. */
  private unconfirmed = false;
  /** The last sign-in or sign-out begun here: the end of an earlier one changes nothing. */
  private work = {};
  /** The last status asked for: an earlier answer that comes later is not shown. */
  private asked = {};

  constructor(private readonly api: ChatGPTApi, private readonly options: PlanPanelOptions) {
    this.copy = textIn(options.locale).onboarding.chatgpt;
  }

  /** Shows the sign-in as it stands, also one that began before this page was drawn. */
  open(): void {
    this.node.replaceChildren(this.status, this.body, this.error);
    this.node.hidden = false;
    this.api.watch(() => void this.read(false));
    void this.read(false);
  }

  /** Takes the panel off the page; a sign-in begun here that still waits for the browser ends. Nothing that comes later is shown. */
  close(): void {
    if (this.busy === "signing in") void this.api.cancel();
    this.api.watch(() => {});
    this.asked = {};
    this.now = OUT;
    this.known = this.unread = false;
    this.node.hidden = true;
    this.body.replaceChildren();
    setText(this.status, "");
    setText(this.error, "");
    this.node.replaceChildren();
  }

  /** Whether the plan can be used, so that a model can be picked. */
  ready(): boolean {
    return this.now.signedIn && this.now.plan === true && this.busy === null && !this.now.waiting && !this.unread;
  }

  /** Whether a sign-in is under way, or was made. */
  begun(): boolean {
    return this.waits() || this.now.signedIn;
  }

  private waits(): boolean {
    return this.busy === "signing in" || this.now.waiting;
  }

  private async read(again: boolean): Promise<void> {
    if (this.node.hidden) return;
    const mine = (this.asked = {});
    try {
      const now = await this.api.status(again);
      if (mine === this.asked) this.take(now);
    } catch (failure) {
      if (mine !== this.asked) return;
      this.unread = true;
      this.fail(failure);
    }
  }

  private readAgain(): void {
    setText(this.error, "");
    void this.read(true);
  }

  private take(now: PlanStatus): void {
    const before = this.now;
    this.now = now;
    this.known = true;
    this.unread = false;
    this.draw();
    if (before.signedIn === now.signedIn && before.plan === now.plan && before.email === now.email) return;
    setText(this.error, "");
    this.options.changed();
    if (now.signedIn && now.plan === true) void this.readModels();
  }

  private fail(failure: unknown): void {
    if (this.node.hidden) return;
    this.known = true;
    this.draw();
    setText(this.error, reasonOf(failure, this.options.locale));
  }

  private async readModels(): Promise<void> {
    const signedIn = this.now;
    const holds = (): boolean => this.now.signedIn && this.now.email === signedIn.email; // not after a sign-out or a close
    try {
      const models = await this.api.models();
      if (holds()) this.options.offered(models);
    } catch (failure) {
      if (holds()) setText(this.error, fill(this.copy.modelsUnread, { why: reasonOf(failure, this.options.locale) }));
    }
  }

  private signIn(another: boolean): void {
    if (!this.now.known) TO_GREET.add(this.api); // OpenAI asks for a note then
    void this.during("signing in", this.api.signIn(another));
  }

  /** Shown at once: the core may still have to end a sign-in that had just finished. */
  private cancel(): void {
    this.busy = null;
    this.work = {};
    this.asked = {}; // an answer from before still says that it waits
    this.now = { ...this.now, waiting: false };
    void this.api.cancel();
    this.draw();
  }

  private signOut(): void {
    void this.during("signing out", this.api.signOut().then((confirmed) => void (this.unconfirmed = !confirmed)));
  }

  private async during(busy: "signing in" | "signing out", work: Promise<unknown>): Promise<void> {
    const mine = (this.work = {});
    this.busy = busy;
    this.known = true;
    this.unconfirmed = false;
    setText(this.error, "");
    this.draw();
    const failure = await work.then(() => null, (why: unknown) => ({ why }));
    if (mine !== this.work || !this.node.isConnected) return; // on a page drawn again, the new panel hears of it
    this.busy = null;
    if (failure !== null) this.fail(failure.why);
    await this.read(false);
  }

  private button(label: string, kind: string, pressed: () => void): HTMLButtonElement {
    const button = el("button", { type: "button", class: kind }, [label]);
    button.addEventListener("click", pressed);
    return button;
  }

  /** How it stands, in words, and what the person can do. */
  private shown(): [kind: string, text: string, below: HTMLElement[]] {
    const { copy, now } = this;
    const about = el("p", { class: "hint" }, [copy.about]);
    if (this.waits()) return ["", copy.waiting, [this.button(copy.cancel, "btn", () => this.cancel())]];
    if (this.busy === "signing out") return ["", copy.signingOut, []];
    if (this.unread) return ["", "", [about, this.button(textIn(this.options.locale).onboarding.tryAgain, "btn primary", () => this.readAgain())]];
    const signIn = this.button(copy.continue, "btn primary", () => this.signIn(false));
    const signOut = this.button(copy.signOut, "btn", () => this.signOut());
    if (!now.signedIn) {
      const another = now.known ? [this.button(copy.another, "inline-link", () => this.signIn(true))] : [];
      return ["", this.unconfirmed ? copy.unconfirmed : "", [about, signIn, ...another]];
    }
    return now.plan === true ? this.signedIn(about, signOut) : ["warn", copy.planOff, [signIn, signOut]];
  }

  private signedIn(about: HTMLElement, signOut: HTMLElement): [kind: string, text: string, below: HTMLElement[]] {
    const { copy, now } = this;
    const usage = this.button(copy.usage, "btn", () => void this.api.openUsage().catch((failure: unknown) => this.fail(failure)));
    const who = now.email === null ? [] : [el("p", { class: "hint" }, [fill(copy.as, { email: now.email })])];
    const below = [...who, about, usage, signOut];
    const { saved, live } = this.options.tasks();
    const save = this.options.saveLabel;
    if (live !== null) return ["ok", fill(copy.liveRuns, { live, save }), below];
    return saved ? ["ok", copy.using, [...this.welcome(), ...below]] : ["ok", fill(copy.saveToUse, { save }), below];
  }

  private welcome(): HTMLElement[] {
    if (!TO_GREET.has(this.api)) return [];
    const gotIt = this.button(this.copy.gotIt, "btn", () => {
      TO_GREET.delete(this.api);
      this.draw();
    });
    return [el("div", { class: "note" }, [el("strong", {}, [this.copy.first]), gotIt])];
  }

  /** Also called once another model is in use. The keyboard stays in the panel when its buttons change. */
  draw(): void {
    if (this.node.hidden || !this.known) return;
    const focused = this.node.contains(document.activeElement) ? document.activeElement : null;
    const [kind, text, below] = this.shown();
    this.status.className = kind;
    setText(this.status, text);
    this.body.replaceChildren(...below);
    const buttons = [...this.body.getElementsByTagName("button")];
    if (focused !== null) (buttons.find(({ textContent }) => textContent === focused.textContent) ?? buttons[0] ?? this.status).focus();
    this.options.drawn();
  }
}
