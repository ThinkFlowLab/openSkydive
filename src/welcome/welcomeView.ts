// The first-run window: one page per missing permission, one for the model and its key, then how to start.
// Windows and Linux need no permission. There the model page always shows, with where each key was found, and the last
// page says how the agent works.
// Pages that are already done are left out, and a permission page moves on by itself once
// the permission is turned on in System Settings.
import { DEMO_MODEL, isDemoModel } from "../core/modelRef";
import { keysLabel, type Platform } from "../core/shortcuts";
import type { Settings } from "../settings/api";
import { inUseNote, type TaskChoice } from "../settings/inUse";
import { createModelPicker, isReady, whileLocked, type ModelChoice, type ModelPickerApi } from "../settings/modelPicker";
import { el, setShown, setText } from "../ui/dom";
import { ProviderList } from "./providerList";
import { CLOUD_SOURCES, reasonOf, VoiceChecklist, type CloudSource, type VoiceSetupApi, type VoiceSource } from "../ui/voiceChecklist";

export interface Permissions {
  accessibility: boolean;
  screen: boolean;
}

/** Streaming: one Gemini Live session hears the person and does the tasks. */
export interface StreamingApi {
  chosen(): Promise<boolean>;
  /** Keeps the voice, and whether Streaming does the tasks, in one save. */
  choose(source: VoiceSource, on: boolean): Promise<void>;
}

/** Safety preferences shown in the welcome summary when known; omitted defaults match app defaults. */
export type SafetyChoice = Partial<Pick<Settings, "pauseOnInput" | "confirmRisky" | "confirmAll">>;

/** Everything the welcome window needs from the core. */
export interface WelcomeApi extends ModelPickerApi {
  platform(): Platform;
  /** Rejects with a message a person can read when the agent is not set up. */
  permissions(): Promise<Permissions>;
  /** Opens System Settings at the first missing permission, with the helper's guide beside it. */
  openGuide(): Promise<void>;
  /** Forgets what macOS granted the helper for this permission, so it can be turned on again. */
  resetPermission(permission: PermissionStep): Promise<void>;
  /** The model kept now, the Custom provider's address, what runs the tasks, and safety flags. */
  choice(): Promise<ModelChoice & TaskChoice & SafetyChoice>;
  /** Hears each time settings were saved, whichever window saved them. */
  watchSettings(changed: () => void): void;
  /** The keys that open the bar, such as "Alt+Space". */
  openShortcut(): Promise<string>;
  /** Sets cloud voice up, or null where it does not run. */
  voice: VoiceSetupApi | null;
  /** Offers Streaming on the voice page, or null where setup leaves it to Settings. */
  streaming: StreamingApi | null;
  /** The voice the person picked, or null: their keys decide it then. */
  voicePicked(): Promise<VoiceSource | null>;
  /** Looks again for keys in the person's environment variables. */
  recheckKeys(): Promise<void>;
  /** Whether speech can be typed for the person without cloud voice. */
  dictation: boolean;
  /** Closes the welcome window; when `openBar` is true, opens the bar right away so the person can start. */
  close(openBar?: boolean): void;
}

export interface Timer {
  every(ms: number, fn: () => void): () => void;
  after(ms: number, fn: () => void): void;
}

export const browserTimer: Timer = {
  every: (ms, fn) => {
    const id = setInterval(fn, ms);
    return () => clearInterval(id);
  },
  after: (ms, fn) => void setTimeout(fn, ms),
};

/** How often a permission page asks whether the permission was turned on. */
export const POLL_MS = 1000;
/** How long "Done" shows before the next page. */
export const ADVANCE_MS = 600;
/** How long a permission page waits before it offers to reset a switch that is on but grants nothing. */
export const STALE_MS = 15000;
/** The helper that System Settings lists, since it is what sees and clicks. */
const HELPER = "Jiuwen CUA";

export type PermissionStep = "accessibility" | "screen";
type Step = PermissionStep | "model" | "voice" | "ready";

const STEP_LABELS: Record<Step, string> = {
  accessibility: "Accessibility",
  screen: "Screen Recording",
  model: "Model",
  voice: "Voice",
  ready: "Ready",
};

const PERMISSION_PAGES: Record<PermissionStep, { title: string; body: string; name: string }> = {
  accessibility: {
    title: "Let openSkydive use your apps",
    body: `Accessibility lets the agent click and type for you. In the list that opens, turn on ${HELPER}: it is the helper openSkydive works through.`,
    name: "Accessibility",
  },
  screen: {
    title: "Let openSkydive see your screen",
    body: `Screen Recording lets the agent see what it is doing. Turn on ${HELPER} in the list, as before.`,
    name: "Screen Recording",
  },
};

export async function createWelcomeView(root: HTMLElement, api: WelcomeApi, timer: Timer = browserTimer): Promise<void> {
  const platform = api.platform();
  const mac = platform === "mac";
  let choice: ModelChoice & TaskChoice & SafetyChoice = await api.choice();
  let modelReady = isDemoModel(choice.model) || isReady(choice, await api.keyStatus(choice.model.provider));
  let granted: Permissions;
  try {
    // Demo needs neither permission, so it is not blocked when the helper is not set up.
    granted =
      mac && !isDemoModel(choice.model) ? await api.permissions() : { accessibility: true, screen: true };
  } catch (error) {
    root.replaceChildren(
      el("main", { class: "welcome" }, [
        el("h1", {}, ["Finish setting up"]),
        el("p", {}, [error instanceof Error ? error.message : String(error)]),
        actions(button("Close", "primary", () => api.close())),
      ]),
    );
    return;
  }
  const shortcut = keysLabel(await api.openShortcut(), platform);

  const steps: Step[] = !mac
    ? ["model", ...voiceStep(api), "ready"]
    : isDemoModel(choice.model)
      ? ["ready"]
      : [
          ...(granted.accessibility ? [] : ["accessibility" as const]),
          ...(granted.screen ? [] : ["screen" as const]),
          ...(modelReady ? [] : ["model" as const]),
          ...voiceStep(api),
          "ready",
        ];
  let index = 0;
  let revision = 0;
  let stopPolling: () => void = () => {};

  const skippableBack = (step: Step): boolean =>
    (step === "voice" && isDemoModel(choice.model)) ||
    (step === "accessibility" && granted.accessibility) ||
    (step === "screen" && granted.screen);

  const previousIndex = (from: number): number | null => {
    for (let i = from - 1; i >= 0; i--) {
      if (!skippableBack(steps[i] as Step)) return i;
    }
    return null;
  };

  const destination = (by: 1 | -1): number | null => {
    if (by === -1) return previousIndex(index);
    let target = Math.max(0, Math.min(index + 1, steps.length - 1));
    // Demo has no cloud voice.
    if (steps[target] === "voice" && isDemoModel(choice.model)) target = Math.min(target + 1, steps.length - 1);
    return target === index ? null : target;
  };

  const go = (by: 1 | -1): void => {
    const target = destination(by);
    if (target === null) return;
    stopPolling();
    stopPolling = () => {};
    index = target;
    render();
  };
  const next = (): void => go(1);
  /** Advances only if the wizard is still on the same rendered page that started an async step. */
  const advanceFrom = (pageRevision: number): void => {
    if (pageRevision === revision) next();
  };
  const back = (): HTMLButtonElement[] => (previousIndex(index) === null ? [] : [button("Back", "", () => go(-1))]);

  function progress(step: Step): HTMLElement {
    return el("div", { class: "progress", "aria-label": `Step ${index + 1} of ${steps.length}` }, [
      el("span", { class: "dots" }, steps.map((_, i) => el("span", { class: i === index ? "dot on" : i < index ? "dot past" : "dot" }))),
      `Step ${index + 1} of ${steps.length} · ${STEP_LABELS[step]}`,
    ]);
  }

  function permissionPage(step: PermissionStep): HTMLElement[] {
    const pageRevision = revision;
    const page = PERMISSION_PAGES[step];
    const status = el("p", { class: "status", role: "status" }, [el("span", { class: "spinner" }), `Waiting for ${page.name}…`]);
    const backButtons = back();
    const syncBack = (): void => {
      const eligible = previousIndex(index) !== null;
      for (const b of backButtons) {
        b.hidden = !eligible;
        b.disabled = !eligible;
      }
    };
    stopPolling = timer.every(POLL_MS, () => {
      void api
        .permissions()
        .then((now) => {
          if (pageRevision !== revision) return;
          granted = now;
          syncBack();
          if (!now[step] || steps[index] !== step) return;
          stopPolling();
          status.replaceChildren(el("span", { class: "ok" }, ["✓ Done"]));
          timer.after(ADVANCE_MS, () => advanceFrom(pageRevision));
        })
        .catch(() => {});
    });
    const stale = el("div", { class: "stale" });
    // Once the page has moved on, `stale` is no longer on screen, so filling it shows nothing.
    timer.after(STALE_MS, () => {
      if (pageRevision === revision) stale.replaceChildren(...staleOffer(api, step, granted[step]));
    });
    return [
      el("h1", {}, [page.title]),
      el("p", {}, [page.body]),
      actions(
        button("Open System Settings", "primary", () => void api.openGuide()),
        button("Not now", "", next),
        ...backButtons,
      ),
      status,
      el("p", { class: "hint" }, ["Not in the list? Drag the app tile from the guide into it."]),
      stale,
    ];
  }

  function modelPage(): HTMLElement[] {
    const pageRevision = revision;
    const error = el("p", { class: "alert", role: "alert" });
    const chosen = (saved: ModelChoice): void => {
      choice = { ...choice, ...saved };
      modelReady = true;
      advanceFrom(pageRevision);
    };
    const demo = button("Use Demo", "", () => void chooseDemo());
    async function chooseDemo(): Promise<void> {
      error.textContent = "";
      try {
        await whileLocked(demo, () => api.saveModel({ model: DEMO_MODEL }));
        chosen({ ...choice, model: DEMO_MODEL });
      } catch (failure) {
        if (pageRevision === revision) error.textContent = failure instanceof Error ? failure.message : String(failure);
      }
    }
    const later = "You can change the model later in Settings → Models.";
    const list = mac ? {} : { chooser: new ProviderList(api) };
    const skip = button("Not now", "", () => void skipped());
    async function skipped(): Promise<void> {
      await whileLocked(skip, async () => {
        // The key may have been found by Check again.
        if (!mac && !isDemoModel(choice.model)) {
          modelReady = await api.keyStatus(choice.model.provider).then((status) => isReady(choice, status), () => modelReady);
        }
      });
      advanceFrom(pageRevision);
    }
    return [
      el("h1", {}, ["Choose your model"]),
      el("p", {}, [mac ? `Use a cloud provider or a model on this computer. ${later}` : `openSkydive looked for keys in your environment variables and the system keychain. ${later}`]),
      createModelPicker(api, { inUse: choice, saveLabel: "Save and continue", actions: [demo, skip, ...back()], saved: chosen, ...list }),
      error,
      el("p", { class: "hint" }, [
        "No key? Demo plays a scripted task. No model runs, nothing is sent over the network, and nothing is clicked or typed.",
      ]),
    ];
  }

  function readyPage(): HTMLElement[] {
    const startButton = button("Start", "primary", () => api.close(true));
    const howDemo = el("p", {}, [
      `Demo is on: it plays a scripted task. No model runs, nothing is sent over the network, and nothing is clicked or typed. Press `,
      el("kbd", {}, [shortcut]),
      `, then say or type anything to play it. Pick a real model in Settings → Models when you have a key.`,
    ]);
    if (isDemoModel(choice.model)) {
      return [el("h1", {}, ["You're set"]), howDemo, actions(startButton, ...back())];
    }
    const missing = [
      ...(granted.accessibility ? [] : ["Accessibility"]),
      ...(granted.screen ? [] : ["Screen Recording"]),
      ...(modelReady ? [] : ["a model"]),
    ];
    if (!mac) {
      return howItWorks(api, shortcut, choice, missing, [startButton, ...back()], (next) => {
        choice = { ...choice, ...next };
      });
    }
    const macTips = macSafetyTips(shortcut, choice);
    const inUse = inUseNow(api, !modelReady, () => macTips.node.isConnected, (next) => {
      choice = { ...choice, ...next };
      macTips.draw(next);
    });
    if (missing.length === 0) {
      return [el("h1", {}, ["You're set"]), macTips.node, ...inUse, actions(startButton, ...back())];
    }
    return [
      el("h1", {}, ["Almost set"]),
      el("p", {}, [`The agent can't act until it has ${missing.join(" and ")}. Go back to finish now, or open this window again from the menu bar: Permissions and key…`]),
      macTips.node,
      ...inUse,
      actions(startButton, ...back()),
    ];
  }

  const pages: Record<Step, () => HTMLElement[]> = {
    accessibility: () => permissionPage("accessibility"),
    screen: () => permissionPage("screen"),
    model: modelPage,
    voice: () => {
      const pageRevision = revision;
      return voicePage(
        api.voice as VoiceSetupApi,
        () => api.voicePicked(),
        api.streaming,
        withoutCloud(api),
        () => advanceFrom(pageRevision),
        () => pageRevision === revision,
        back(),
      );
    },
    ready: readyPage,
  };

  function render(): void {
    revision += 1;
    const step = steps[index] ?? "ready";
    const brand = el("div", { class: "welcome-brand" }, [
      el("img", { src: "/brand/logo.svg", alt: "", width: "22", height: "22" }),
      el("span", {}, ["openSkydive"]),
    ]);
    root.replaceChildren(el("main", { class: "welcome" }, [brand, progress(step), ...pages[step]()]));
    document.documentElement.scrollTop = 0;
    root.querySelector<HTMLElement>("select")?.focus();
  }

  render();
}

/** Settings-aware pause/stop and confirmation guidance shared across macOS, Windows, and Linux. */
function safetyLines({ pauseOnInput = true, confirmRisky = true, confirmAll = false }: SafetyChoice): {
  pause: (string | HTMLElement)[];
  ask: string;
} {
  const pause: (string | HTMLElement)[] = pauseOnInput
    ? ["In Act mode, moving your mouse or typing pauses it (in Background mode, only during steps that take over input). Press ", el("kbd", {}, ["Esc"]), " twice to stop it."]
    : ["Press ", el("kbd", {}, ["Esc"]), " twice to stop it. Pause on mouse or keyboard is off in Settings → Privacy and safety."];
  const ask = confirmAll
    ? "Asks before every click or keystroke. Try Dry run or Guide to preview without clicking."
    : confirmRisky
      ? "Tries to ask before risky steps such as sending, deleting or paying (best effort). Try Dry run or Guide to preview without clicking."
      : "Risky-step confirmations are off in Settings → Privacy and safety. Try Dry run or Guide to preview without clicking.";
  return { pause, ask };
}

/** Mac quick-start tips that match the person's effective safety settings. */
function macSafetyTips(shortcut: string, initial: SafetyChoice): { node: HTMLElement; draw: (next: SafetyChoice) => void } {
  const node = el("ul", { class: "how", "data-part": "mac-tips" });
  const draw = (safety: SafetyChoice): void => {
    const { pause, ask } = safetyLines(safety);
    node.replaceChildren(
      el("li", {}, ["Press ", el("kbd", {}, [shortcut]), ", then say or type what to do."]),
      el("li", {}, pause),
      el("li", {}, [ask]),
    );
  };
  draw(initial);
  return { node, draw };
}

/** What runs the tasks and which voice is set as setup ends, read again when settings change; nothing while the model is `missing`. */
function inUseNow(
  api: WelcomeApi,
  missing: boolean,
  isConnected?: () => boolean,
  onRead?: (next: ModelChoice & TaskChoice & SafetyChoice) => void,
): HTMLElement[] {
  if (missing) {
    if (onRead !== undefined) {
      api.watchSettings(() => (isConnected?.() ?? true) && void api.choice().then(onRead, () => {}));
    }
    return [];
  }
  const { voice } = api;
  const { node, draw } = inUseNote(voice === null ? null : () => voice.chosen(), api.dictation);
  const read = (): void =>
    void api.choice().then((next) => {
      draw(next);
      onRead?.(next);
    }, () => {});
  read();
  api.watchSettings(() => node.isConnected && read());
  return [node];
}

/** The last page on Windows and Linux: how to start, pause and stop the agent, and when it asks. */
function howItWorks(
  api: WelcomeApi,
  shortcut: string,
  initial: SafetyChoice,
  missing: string[],
  buttons: HTMLElement[],
  onChoice: (next: ModelChoice & TaskChoice & SafetyChoice) => void,
): HTMLElement[] {
  const talks = api.voice !== null || api.dictation;
  const voice = api.voice === null
    ? "Cloud voice and Streaming are not available on Linux yet."
    : "If Gemini is your voice, it listens whenever you open the bar, unless you turn it off. Other cloud voices do once you leave them on.";
  const list = el("ul", { class: "how" });
  const draw = (safety: SafetyChoice): void => {
    const { pause, ask } = safetyLines(safety);
    const lines: (string | HTMLElement)[][] = [
      ["Press ", el("kbd", {}, [shortcut]), `, then ${talks ? "say or type" : "type"} what to do.`],
      pause,
      [ask],
      [voice],
      ["To change a key, open Setup and keys… from the tray icon."],
    ];
    list.replaceChildren(...lines.map((line) => el("li", {}, line)));
  };
  draw(initial);
  const inUse = inUseNow(api, missing.length > 0, () => list.isConnected, (next) => {
    onChoice(next);
    draw(next);
  });
  const gap = `The agent can't act until it has ${missing.join(" and ")}. Go back, or open this window again from the tray icon: Setup and keys…`;
  return [
    el("h1", {}, [missing.length === 0 ? "How it works" : "Almost set"]),
    ...(missing.length === 0 ? [] : [el("p", {}, [gap])]),
    list,
    ...inUse,
    actions(...buttons),
  ];
}

const voiceStep = (api: WelcomeApi): Step[] => (api.voice === null ? [] : ["voice"]);

const VOICES: CloudSource[] = [CLOUD_SOURCES.gemini, CLOUD_SOURCES.openai, CLOUD_SOURCES.openrouter, CLOUD_SOURCES.qwen];

function voiceOption(value: string, title: string, about: string): { box: HTMLInputElement; node: HTMLElement } {
  const box = el("input", { type: "radio", name: "voice", value });
  return { box, node: el("label", { class: "voice-option" }, [box, el("strong", {}, [title]), el("span", { class: "hint" }, [about])]) };
}

/** The choice that keeps cloud voice off: its name, and what happens to what the person says. */
function withoutCloud(api: WelcomeApi): [title: string, about: string] {
  if (!api.dictation) return ["Typing", "This computer has no dictation. Free."];
  const where = api.platform() === "mac" ? "Your speech becomes text on this Mac." : "The system's speech recognition may send your audio to its maker.";
  return ["Dictation", `${where} Free.`];
}

const speechGoes = ({ id, maker }: CloudSource): string =>
  id === "gemini" ? "Gemini listens whenever you open the bar, and gets your speech." : `When you turn it on, your speech goes to ${maker}.`;

/** The voice setup for a page that keeps nothing before Save and continue. A pasted key is stored at once, and changes no voice. */
function keptOnSave(api: VoiceSetupApi): VoiceSetupApi {
  const allowed = new Set<VoiceSource>();
  return {
    ...api,
    choose: async (source) => void allowed.add(source),
    async key(source) {
      const key = await api.key(source);
      return key.state === "found" && allowed.has(source) ? { ...key, state: "ready" } : key;
    },
    async storeKey(variable, key) {
      // With no voice picked, the core takes Gemini once it has its key.
      if (variable === "GEMINI_API_KEY" && (await api.chosen()) === "dictation") await api.keepDictation();
      await api.storeKey(variable, key);
    },
  };
}

/** Dictation selected on the page wins over a voice that only a key had decided. */
async function keepDictation(api: VoiceSetupApi, everPicked: () => Promise<VoiceSource | null>): Promise<void> {
  if ((await everPicked()) === null && (await api.chosen()) !== "dictation") await api.choose("dictation");
}

/** How the person talks. Picking cloud voice keeps the choice and turns no microphone on here. */
function voicePage(
  api: VoiceSetupApi,
  everPicked: () => Promise<VoiceSource | null>,
  streaming: StreamingApi | null,
  free: [title: string, about: string],
  next: () => void,
  isCurrent: () => boolean,
  back: HTMLButtonElement[],
): HTMLElement[] {
  const dictation = voiceOption("dictation", ...free);
  const cloud = voiceOption("cloud", "Cloud voice (preview)", "Change a task while it runs. The provider bills you.");
  const stream = voiceOption("streaming", "Streaming (experimental)", "One Gemini session hears you and acts. Faster, may get steps wrong.");
  const list = el("select", { "aria-label": "Voice provider" }, VOICES.map(({ id, label }) => el("option", { value: id }, [label])));
  const goes = el("p", { class: "hint" });
  const error = el("p", { class: "alert", role: "alert" });
  let busy = false;
  const save = button("Save and continue", "primary", () => void keep());
  const skip = button("Not now", "", () => void leave());
  const checklist = new VoiceChecklist(keptOnSave(api), () => void (save.disabled = busy || checklist.ready !== true), () => {});
  const details = el("div", { class: "voice-details" }, [list, goes, checklist.node]);
  const fields = el("fieldset", { class: "voice-fields" }, [
    dictation.node,
    cloud.node,
    ...(streaming === null ? [] : [stream.node]),
    details,
  ]);
  const setBusy = (on: boolean): void => {
    busy = on;
    fields.disabled = on;
    save.disabled = on || checklist.ready !== true;
    skip.disabled = on;
    for (const b of back) b.disabled = on;
  };
  const picked = (): CloudSource =>
    stream.box.checked ? CLOUD_SOURCES.gemini : (VOICES.find(({ id }) => id === list.value) as CloudSource);
  function draw(): void {
    const online = cloud.box.checked || stream.box.checked;
    setShown(details, online);
    setShown(list, cloud.box.checked);
    setText(goes, stream.box.checked
      ? "For typed tasks too, Google gets your request, window text and screenshots. It gets your speech whenever you open the bar."
      : speechGoes(picked()));
    checklist.show(online ? picked() : null);
  }
  async function keep(): Promise<void> {
    if (busy) return;
    setBusy(true);
    error.textContent = "";
    try {
      const source = dictation.box.checked ? "dictation" : (picked().id as VoiceSource);
      await (streaming === null ? api.choose(source) : streaming.choose(source, stream.box.checked));
      next();
    } catch (failure) {
      if (!isCurrent()) return;
      setBusy(false);
      error.textContent = failure instanceof Error ? failure.message : String(failure);
    }
  }
  async function leave(): Promise<void> {
    if (busy) return;
    setBusy(true);
    error.textContent = "";
    try {
      if (clicked === dictation.box) await keepDictation(api, everPicked);
      next();
    } catch (failure) {
      if (!isCurrent()) return;
      setBusy(false);
      setText(error, reasonOf(failure));
    }
  }
  let clicked: HTMLElement | null = null;
  for (const node of [dictation.box, cloud.box, stream.box, list]) {
    node.addEventListener("change", () => {
      if (busy) return;
      clicked = node;
      draw();
    });
  }
  dictation.box.checked = true;
  draw();
  void Promise.all([api.chosen(), streaming === null ? false : streaming.chosen()]).then(([kept, on]) => {
    if (busy || !isCurrent() || clicked !== null || (kept === "dictation" && !on)) return;
    (on ? stream : cloud).box.checked = true;
    if (kept !== "dictation") list.value = kept;
    draw();
  }, () => {}); // Unread, the page starts on dictation, where the person can pick.
  return [
    el("h1", {}, ["Choose how you talk"]),
    el("p", {}, [streaming === null
      ? "You can change this later in Settings → Voice."
      : "Change it later in Settings → Voice, or Streaming in Settings → Models."]),
    fields, error,
    actions(save, skip, ...back),
  ];
}

/** What a permission page shows when its switch may be on for another build of the helper. */
function staleOffer(api: WelcomeApi, step: PermissionStep, arrived: boolean): HTMLElement[] {
  if (arrived) return [];
  const note = el("p", { class: "hint" }, [
    `Already on? That switch may belong to another copy of ${HELPER}. Reset it, then turn it on again.`,
  ]);
  const error = el("p", { class: "alert", role: "alert" });
  const reset = button("Reset and ask again", "", () => void run());
  async function run(): Promise<void> {
    reset.disabled = true;
    error.textContent = "";
    try {
      await api.resetPermission(step);
      note.textContent = `Reset. Drag ${HELPER} from the guide into the list, then turn it on.`;
      await api.openGuide();
    } catch (failure) {
      error.textContent = failure instanceof Error ? failure.message : String(failure);
    }
    reset.disabled = false;
  }
  return [note, actions(reset), error];
}

function button(label: string, kind: string, onClick: () => void): HTMLButtonElement {
  const node = el("button", { type: "button", class: kind ? `btn ${kind}` : "btn" }, [label]);
  node.addEventListener("click", onClick);
  return node;
}

function actions(...buttons: HTMLElement[]): HTMLElement {
  return el("div", { class: "actions" }, buttons);
}
