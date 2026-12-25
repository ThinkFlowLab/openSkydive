// The first-run window: what runs the tasks, its connection, one page per missing permission, then how to start.
// Windows and Linux need no permission. There the model pages always show, and the last page says how the agent works.
// Pages that are already done are left out, and a permission page moves on by itself once
// the permission is turned on in System Settings.
import { DEMO_MODEL, formatModelRef, isDemoModel } from "../core/modelRef";
import { keysLabel, type Platform } from "../core/shortcuts";
import { onboardingCopy, resolveUiLocale, type OnboardingCopy, type UiLocale } from "../core/uiLocale";
import type { ModelConnectionState, Settings } from "../settings/api";
import { inUseNote, type TaskChoice } from "../settings/inUse";
import { isReady, type ModelChoice } from "../settings/modelPicker";
import { el } from "../ui/dom";
import { connectPage, type ConnectApi } from "./connectPage";
import type { ModelRoute } from "./providerList";
import { type VoiceSetupApi, type VoiceSource } from "../ui/voiceChecklist";

export interface Permissions {
  accessibility: boolean;
  screen: boolean;
}

/** Safety and locale preferences shown in the welcome summary when known; omitted defaults match app defaults. */
export type SafetyChoice = Partial<Pick<Settings, "pauseOnInput" | "confirmRisky" | "confirmAll" | "language">>;

/** Everything the welcome window needs from the core. */
export interface WelcomeApi extends ConnectApi {
  platform(): Platform;
  /** Rejects with a message a person can read when the agent is not set up. */
  permissions(): Promise<Permissions>;
  /** Opens System Settings at the first missing permission, with the helper's guide beside it. */
  openGuide(): Promise<void>;
  /** Forgets what macOS granted the helper for this permission, so it can be turned on again. */
  resetPermission(permission: PermissionStep): Promise<void>;
  /** The model kept now, the Custom provider's address, what runs the tasks, and safety/language flags. */
  choice(): Promise<ModelChoice & TaskChoice & SafetyChoice>;
  /** Hears each time settings were saved, whichever window saved them. */
  watchSettings(changed: () => void): void;
  /** The keys that open the bar, such as "Alt+Space". */
  openShortcut(): Promise<string>;
  /** Reads the voice in use and keeps dictation, or null where cloud voice does not run. */
  voice: Pick<VoiceSetupApi, "chosen" | "keepDictation"> | null;
  /** Optional explicit UI locale override (used by tests); defaults to `resolveUiLocale(choice.uiLanguage)`. */
  uiLocale?: UiLocale;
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
type Step = "start" | "connect" | PermissionStep | "ready";

function permissionCopy(step: PermissionStep, copy: OnboardingCopy): { title: string; body: string; name: string } {
  return step === "accessibility"
    ? { title: copy.accessibilityTitle, body: copy.accessibilityBody(HELPER), name: copy.stepLabel("accessibility") }
    : { title: copy.screenTitle, body: copy.screenBody(HELPER), name: copy.stepLabel("screen") };
}

export async function createWelcomeView(root: HTMLElement, api: WelcomeApi, timer: Timer = browserTimer): Promise<void> {
  const platform = api.platform();
  const mac = platform === "mac";
  let choice: ModelChoice & TaskChoice & SafetyChoice = await api.choice();
  const locale = (): UiLocale => api.uiLocale ?? resolveUiLocale(choice.uiLanguage);
  const copy = (): OnboardingCopy => onboardingCopy(locale());
  let modelReady = isDemoModel(choice.model) || isReady(choice, await api.keyStatus(choice.model.provider));
  // Session only. Saving the same model again cannot turn a failed probe into a success.
  let connection: ModelConnectionState = "not_tested";
  let granted: Permissions;
  try {
    granted = mac ? await api.permissions() : { accessibility: true, screen: true };
  } catch (error) {
    if (!isDemoModel(choice.model)) {
      const t = copy();
      root.replaceChildren(
        el("main", { class: "welcome" }, [
          el("h1", {}, [t.welcomeErrorTitle]),
          el("p", {}, [error instanceof Error ? error.message : String(error)]),
          actions(button(t.close, "primary", () => api.close())),
        ]),
      );
      return;
    }
    // Demo needs neither permission, so it is not blocked when the helper is not set up.
    granted = { accessibility: false, screen: false };
  }
  const shortcut = keysLabel(await api.openShortcut(), platform);

  /** Set on the first page. Null there, and after Not now: the Connect page is then left out. */
  let route: ModelRoute | null = null;
  const steps: Step[] = [
    ...(mac && modelReady && !isDemoModel(choice.model) ? [] : ["start" as const, "connect" as const]),
    ...(granted.accessibility ? [] : ["accessibility" as const]),
    ...(granted.screen ? [] : ["screen" as const]),
    "ready",
  ];
  let index = 0;
  let revision = 0;
  let stopPolling: () => void = () => {};

  /** The steps the choice so far leads through: Demo needs no key and no permission. */
  const planned = (): Step[] => {
    const demo = isDemoModel(choice.model) && route === null;
    return demo ? steps.filter((step) => step === "start" || step === "ready") : steps;
  };
  const isOpen = (step: Step): boolean => {
    if (step === "accessibility" || step === "screen") return !granted[step];
    return step !== "connect" || route !== null;
  };

  const destination = (by: 1 | -1): number | null => {
    for (let i = index + by; ; i += by) {
      const step = steps[i];
      if (step === undefined) break;
      if (planned().includes(step) && isOpen(step)) return i;
    }
    return null;
  };

  const goTo = (target: number | null): void => {
    if (target === null || target === index) return;
    stopPolling();
    stopPolling = () => {};
    index = target;
    render();
  };

  const go = (by: 1 | -1): void => goTo(destination(by));
  const jumpTo = (step: Step): void => {
    const target = steps.indexOf(step);
    if (target >= 0) goTo(target);
  };
  const next = (): void => go(1);
  /** Advances only if the wizard is still on the same rendered page that started an async step. */
  const advanceFrom = (pageRevision: number): void => {
    if (pageRevision === revision) next();
  };
  const back = (): HTMLButtonElement[] => (destination(-1) === null ? [] : [button(copy().back, "", () => go(-1))]);

  function progress(step: Step): HTMLElement {
    const t = copy();
    const plan = planned();
    const at = plan.indexOf(step);
    return el("div", { class: "progress", "aria-label": `Step ${at + 1} of ${plan.length}` }, [
      el("span", { class: "dots" }, plan.map((_, i) => el("span", { class: i < at ? "step-mark done" : i === at ? "step-mark on" : "step-mark" }))),
      t.stepProgress(at + 1, plan.length, step === "ready" && connection === "failed" ? t.almostSetTitle : t.stepLabel(step)),
    ]);
  }

  function permissionPage(step: PermissionStep): HTMLElement[] {
    const pageRevision = revision;
    const t = copy();
    const page = permissionCopy(step, t);
    const status = el("p", { class: "status", role: "status" }, [el("span", { class: "spinner" }), t.waitingFor(page.name)]);
    const backButtons = back();
    const syncBack = (): void => {
      const eligible = destination(-1) !== null;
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
          status.replaceChildren(el("span", { class: "ok" }, [t.doneCheck]));
          timer.after(ADVANCE_MS, () => advanceFrom(pageRevision));
        })
        .catch(() => {});
    });
    const stale = el("div", { class: "stale" });
    // Once the page has moved on, `stale` is no longer on screen, so filling it shows nothing.
    timer.after(STALE_MS, () => {
      if (pageRevision === revision) stale.replaceChildren(...staleOffer(api, step, granted[step], t));
    });
    return [
      el("h1", {}, [page.title]),
      el("p", {}, [page.body]),
      actions(
        button(t.openSystemSettings, "primary", () => void api.openGuide()),
        button(t.notNow, "", next),
        ...backButtons,
      ),
      status,
      el("p", { class: "hint" }, [t.dragHint]),
      stale,
    ];
  }

  /** Saves Demo from a page's button; `locked` wait meanwhile, and `error` says why it was refused. */
  async function useDemo(locked: HTMLButtonElement[], error: HTMLElement): Promise<boolean> {
    const pageRevision = revision;
    for (const b of locked) b.disabled = true;
    error.textContent = "";
    try {
      await api.saveModel({ model: DEMO_MODEL });
      choice = { ...choice, model: DEMO_MODEL };
      connection = "not_tested";
      return pageRevision === revision;
    } catch (failure) {
      for (const b of locked) b.disabled = false;
      error.textContent = failure instanceof Error ? failure.message : String(failure);
      return false;
    }
  }

  function startPage(): HTMLElement[] {
    const t = copy();
    route = null;
    const error = el("p", { class: "alert", role: "alert" });
    const take = (picked: ModelRoute): void => {
      route = picked;
      goTo(steps.indexOf("connect"));
    };
    const cards = [
      card(t.cloudCard, () => take("cloud")),
      card(t.ownCard, () => take("own")),
      card(t.demoCard, () => void useDemo(all, error).then((done) => done && next())),
    ];
    const all = [...cards, button(t.notNow, "", next)];
    return [
      el("h1", {}, [t.startTitle]),
      el("p", {}, [t.startLead]),
      ...cards,
      error,
      actions(all[3] as HTMLButtonElement),
    ];
  }

  function modelPage(): HTMLElement[] {
    const pageRevision = revision;
    return connectPage(forTasksOnly(api), {
      route: route as ModelRoute,
      lookForAllKeys: !mac,
      inUse: choice,
      locale: locale(),
      copy: copy(),
      skip: button(copy().notNow, "", () => void leave()),
      back: back(),
      isCurrent: () => pageRevision === revision,
      saved: (saved) => {
        connection = "not_tested";
        choice = { ...choice, ...saved };
        modelReady = true;
      },
      tested: (state) => void (connection = state),
      next: () => advanceFrom(pageRevision),
    });
    async function leave(): Promise<void> {
      if (isDemoModel(choice.model)) route = null;
      else {
        // The key may have been found by Check again.
        modelReady = await api.keyStatus(choice.model.provider).then((status) => isReady(choice, status), () => modelReady);
      }
      advanceFrom(pageRevision);
    }
  }

  function readyPage(): HTMLElement[] {
    const pageRevision = revision;
    const t = copy();
    const startButton = button(t.start, "primary", () => api.close(true));
    const howDemo = el("p", {}, [t.demoReadyPrefix, el("kbd", {}, [shortcut]), t.demoReadySuffix]);
    if (isDemoModel(choice.model)) {
      return [el("h1", {}, [t.readyTitle]), howDemo, actions(startButton, ...back())];
    }
    if (connection === "failed") {
      return [
        el("h1", {}, [t.almostSetTitle]),
        el("p", { class: "alert", role: "alert" }, [t.retryConnection(formatModelRef(choice.model))]),
        actions(button(t.setUpModel, "primary", () => jumpTo(route === null ? "start" : "connect")), button(t.notNow, "", () => api.close(false)), ...back()),
      ];
    }
    const missingKeys = missingParts(granted, modelReady);
    const missing = missingKeys.map((k) => t.missingNames[k]);
    const fixError = el("p", { class: "alert", role: "alert" });
    const fixButtons: HTMLButtonElement[] = [];
    if (missingKeys.includes("accessibility") || missingKeys.includes("screen")) {
      const firstPerm = missingKeys.includes("accessibility") ? "accessibility" : "screen";
      fixButtons.push(button(t.finishPermissions, "primary", () => jumpTo(firstPerm)));
    }
    if (missingKeys.includes("model")) {
      fixButtons.push(button(t.setUpModel, fixButtons.length === 0 ? "primary" : "", () => jumpTo("start")));
      fixButtons.push(button(t.tryDemoFirst, "", () => void useDemo(endButtons, fixError).then((done) => done && render())));
    }
    const endButtons: HTMLButtonElement[] =
      missingKeys.length === 0 ? [startButton, ...back()] : [...fixButtons, button(t.start, "", () => api.close(true)), ...back()];
    const missingText = missing.join(t.missingJoiner);
    return [
      el("h1", {}, [missing.length === 0 ? t.readyTitle : t.almostSetTitle]),
      ...(missing.length === 0 ? [firstTask(t)] : [el("p", {}, [mac ? t.almostSetMac(missingText) : t.almostSetOther(missingText)])]),
      ...tipsAndInUse(api, shortcut, choice, !modelReady, t, (nextChoice) => void (choice = { ...choice, ...nextChoice })),
      fixError,
      actions(...endButtons),
    ];
  }

  const pages: Record<Step, () => HTMLElement[]> = {
    start: startPage,
    connect: modelPage,
    accessibility: () => permissionPage("accessibility"),
    screen: () => permissionPage("screen"),
    ready: readyPage,
  };

  /** Whether the model answered; nothing where the page says that it is missing or failed, or that Demo is on. */
  function connectionLine(): HTMLElement[] {
    if (!modelReady || isDemoModel(choice.model) || connection === "failed") return [];
    const model = formatModelRef(choice.model);
    if (connection === "verified") return [el("p", { class: "ok" }, [copy().connectionVerifiedFor(model)])];
    return [el("p", { class: "hint" }, [copy().uncheckedModel(model)])];
  }

  function render(): void {
    revision += 1;
    const step = steps[index] ?? "ready";
    const brand = el("div", { class: "welcome-brand" }, [
      el("img", { src: "/brand/logo.svg", alt: "", width: "22", height: "22" }),
      el("span", {}, ["openSkydive"]),
    ]);
    const content = pages[step]();
    if (step === "ready") content.splice(1, 0, ...connectionLine());
    root.replaceChildren(el("main", { class: "welcome" }, [brand, progress(step), ...content]));
    document.documentElement.scrollTop = 0;
  }

  render();
}

/** What a real task still needs, in the order setup asks for it on a Mac's last page. */
function missingParts(granted: Permissions, modelReady: boolean): ("accessibility" | "screen" | "model")[] {
  const all = [["accessibility", granted.accessibility], ["screen", granted.screen], ["model", modelReady]] as const;
  return all.filter(([, there]) => !there).map(([part]) => part);
}

/** Settings-aware pause/stop and confirmation guidance shared across macOS, Windows, and Linux. */
function safetyLines(
  { pauseOnInput = true, confirmRisky = true, confirmAll = false }: SafetyChoice,
  t: OnboardingCopy,
): { pause: (string | HTMLElement)[]; ask: string } {
  const [before, after] = pauseOnInput ? t.pauseTipOn : t.pauseTipOff;
  const pause: (string | HTMLElement)[] = [before, el("kbd", {}, ["Esc"]), after];
  const ask = confirmAll ? t.askAllTip : confirmRisky ? t.askRiskyTip : t.askOffTip;
  return { pause, ask };
}

/** With no voice picked, a Gemini key given to the app, or used by a Google task model, makes Gemini listen with the bar.
 * Setup connects a model for tasks only, so it keeps dictation first. */
function forTasksOnly(api: WelcomeApi): ConnectApi {
  async function keepDictation(): Promise<void> {
    if (api.voice !== null && (await api.voice.chosen()) === "dictation") await api.voice.keepDictation();
  }
  return {
    ...api,
    storeKey: async (variable, key) => {
      if (variable === "GEMINI_API_KEY") await keepDictation();
      await api.storeKey(variable, key);
    },
    saveModel: async (change) => {
      if (change.model.provider === "google") await keepDictation();
      await api.saveModel(change);
    },
  };
}

/** What happens to what the person says; nothing for a voice that could not be read. */
function voiceTip(source: VoiceSource | null, { dictation, platform }: WelcomeApi, t: OnboardingCopy): string[] {
  if (source === null) return [];
  if (source !== "dictation") return [t.otherVoiceNote];
  if (!dictation) return [];
  return [platform() === "mac" ? t.dictationNoteMac : t.dictationNoteOther];
}

function tips(api: WelcomeApi, shortcut: string, safety: SafetyChoice, source: VoiceSource | null, t: OnboardingCopy): HTMLElement[] {
  const { pause, ask } = safetyLines(safety, t);
  const lines: (string | HTMLElement)[][] = [
    [t.pressShortcutPrefix, el("kbd", {}, [shortcut]), t.pressShortcutSuffix(api.voice !== null || api.dictation)],
    voiceTip(source, api, t),
    pause,
    [ask],
    api.voice === null ? [t.linuxVoiceNote] : [],
    api.platform() === "mac" ? [] : [t.trayKeyNote],
  ];
  return lines.filter(([first]) => first !== undefined).map((line) => el("li", {}, line));
}

/** How to start, talk, pause and stop, then what runs the tasks and which voice is set. Read again when settings change. */
function tipsAndInUse(
  api: WelcomeApi,
  shortcut: string,
  initial: SafetyChoice,
  modelMissing: boolean,
  t: OnboardingCopy,
  onChoice: (next: ModelChoice & TaskChoice & SafetyChoice) => void,
): HTMLElement[] {
  const { voice } = api;
  const list = el("ul", { class: "how" }, tips(api, shortcut, initial, null, t));
  const chosen = async (): Promise<VoiceSource> => (voice === null ? "dictation" : voice.chosen());
  const inUse = inUseNote(chosen, api.dictation);
  const read = (): void =>
    void Promise.all([api.choice(), chosen().catch(() => null)]).then(([next, source]) => {
      if (!modelMissing) inUse.draw(next);
      onChoice(next);
      list.replaceChildren(...tips(api, shortcut, next, source, t));
    }, () => {});
  read();
  api.watchSettings(() => list.isConnected && read());
  return modelMissing ? [list] : [list, inUse.node];
}

/** The panel offers the same task under its box until a task was done. */
const firstTask = (t: OnboardingCopy): HTMLElement =>
  el("div", { class: "first-task" }, [el("strong", {}, [t.firstTaskTitle]), el("span", {}, [t.firstTaskBody(t.starters[0])])]);

/** What a permission page shows when its switch may be on for another build of the helper. */
function staleOffer(api: WelcomeApi, step: PermissionStep, arrived: boolean, t: OnboardingCopy): HTMLElement[] {
  if (arrived) return [];
  const note = el("p", { class: "hint" }, [
    `Already on? That switch may belong to another copy of ${HELPER}. Reset it, then turn it on again.`,
  ]);
  const error = el("p", { class: "alert", role: "alert" });
  const reset = button(t.resetAndAskAgain, "", () => void run());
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

/** A choice on the first page: its name, and what it means. */
function card([name, about]: readonly [string, string], onClick: () => void): HTMLButtonElement {
  const node = el("button", { type: "button", class: "start-card" }, [el("strong", {}, [name]), el("span", {}, [about])]);
  node.addEventListener("click", onClick);
  return node;
}

function actions(...buttons: HTMLElement[]): HTMLElement {
  return el("div", { class: "actions" }, buttons);
}
