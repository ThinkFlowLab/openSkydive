// The first-run window: what runs the tasks, its connection, the macOS permissions, then how to start.
// Windows and Linux need no permission. There the model pages always show, and the last page says how the agent works.
// Pages that are already done are left out.
import { DEMO_MODEL, formatModelRef, isDemoModel } from "../core/modelRef";
import { reasonOf } from "../core/said";
import { openKeyLost } from "../core/keyTrouble";
import { keysLabel, type KeyTrouble, type Platform } from "../core/shortcuts";
import { fill, fillParts, listed, resolveUiLocale, textIn, type OnboardingText, type UiLocale } from "../i18n";
import type { ModelConnectionState, Settings } from "../settings/api";
import { inUseNote, type TaskChoice } from "../settings/inUse";
import { isReady, type ModelChoice } from "../settings/modelPicker";
import { el } from "../ui/dom";
import { connectPage, type ConnectApi } from "./connectPage";
import { firstMissing, permissionsPage, type Permissions, type PermissionsApi, type Timer } from "./permissionsPage";
import type { ModelRoute } from "./providerList";
import type { VoiceSetupApi, VoiceSource } from "../ui/voiceChecklist";

/** Safety and locale preferences shown in the welcome summary when known; omitted defaults match app defaults. */
export type SafetyChoice = Partial<Pick<Settings, "pauseOnInput" | "confirmRisky" | "confirmAll" | "language">>;

/** Everything the welcome window needs from the core. */
export interface WelcomeApi extends ConnectApi, PermissionsApi {
  platform(): Platform;
  /** The model kept now, the Custom provider's address, what runs the tasks, and safety/language flags. */
  choice(): Promise<ModelChoice & TaskChoice & SafetyChoice>;
  /** Hears each time settings were saved, whichever window saved them. */
  watchSettings(changed: () => void): void;
  /** The keys that open the bar, such as "Alt+Space". */
  openShortcut(): Promise<string>;
  /** What is wrong with those keys, and the other ones that open the bar. */
  openKeyTrouble(): Promise<KeyTrouble["open"]>;
  /** Reads the voice in use and keeps dictation, or null where cloud voice does not run. */
  voice: Pick<VoiceSetupApi, "chosen" | "keepDictation"> | null;
  /** Optional explicit UI locale override (used by tests); defaults to `resolveUiLocale(choice.uiLanguage)`. */
  uiLocale?: UiLocale;
  /** Whether speech can be typed for the person without cloud voice. */
  dictation: boolean;
  /** Closes the welcome window; when `openBar` is true, opens the bar right away so the person can start. */
  close(openBar?: boolean): void;
}

export const browserTimer: Timer = {
  every: (ms, fn) => {
    const id = setInterval(fn, ms);
    return () => clearInterval(id);
  },
  after: (ms, fn) => void setTimeout(fn, ms),
};

type Step = "start" | "connect" | "permissions" | "ready";

/** Whether drawing this page again would lose what the person chose or typed, or the end of what runs. */
function keepsPage(root: HTMLElement, step: Step): boolean {
  const said = [...root.querySelectorAll("[role=alert]")].some(({ textContent }) => textContent !== "");
  return step === "connect" || said || root.querySelector("button:disabled:not([hidden])") !== null;
}

/** Whether the model has what it needs; `before` where that cannot be read. */
const readyNow = async (api: WelcomeApi, choice: ModelChoice, before: boolean): Promise<boolean> =>
  isDemoModel(choice.model) || api.keyStatus(choice.model.provider).then((status) => isReady(choice, status), () => before);

/** For the last page: the person may have signed out, here or in Settings, since the model was found ready. */
const onceChanged = (reading: Promise<boolean>, before: boolean, isCurrent: () => boolean, changed: (ready: boolean) => void): void =>
  void reading.then((ready) => isCurrent() && ready !== before && changed(ready));

/** What a test found holds for the model that it tested. */
const stillTested = (found: ModelConnectionState, before: ModelChoice, now: ModelChoice): ModelConnectionState =>
  formatModelRef(before.model) === formatModelRef(now.model) ? found : "not_tested";

type Kept = Awaited<ReturnType<WelcomeApi["choice"]>>;

/** What Settings changes is taken now; a page that would lose something is drawn in another language only when it is opened next. */
function followSettings(api: WelcomeApi, root: HTMLElement, step: () => Step, take: (now: Kept) => void, render: () => void): void {
  api.watchSettings(() => void api.choice().then((now) => {
    const { uiLanguage } = now;
    take(now);
    if (uiLanguage === undefined) return;
    if (resolveUiLocale(uiLanguage) !== root.lang && !keepsPage(root, step())) render();
  }, () => {}));
}

export async function createWelcomeView(root: HTMLElement, api: WelcomeApi, timer: Timer = browserTimer): Promise<void> {
  const platform = api.platform();
  const mac = platform === "mac";
  let choice: ModelChoice & TaskChoice & SafetyChoice = await api.choice();
  const locale = (): UiLocale => api.uiLocale ?? resolveUiLocale(choice.uiLanguage);
  const copy = (): OnboardingText => textIn(locale()).onboarding;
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
          el("p", {}, [reasonOf(error, locale())]),
          actions(button(t.close, "primary", () => api.close())),
        ]),
      );
      return;
    }
    // Demo needs neither permission, so it is not blocked when the helper is not set up.
    granted = { accessibility: false, screen: false };
  }
  const trouble = await api.openKeyTrouble();
  const shortcut = keysLabel(trouble?.instead ?? (await api.openShortcut()), platform);
  /** Said where no key opens the bar. */
  const noKey = (): HTMLElement[] => (trouble === null || trouble.instead !== null ? [] : [el("p", { class: "alert", role: "alert" }, [openKeyLost(trouble, platform, locale())])]);

  /** Set on the first page. Null there, and after Not now: the Connect page is then left out. */
  let route: ModelRoute | null = null;
  const steps: Step[] = [
    ...(mac && modelReady && !isDemoModel(choice.model) ? [] : ["start" as const, "connect" as const]),
    ...(firstMissing(granted) === null ? [] : ["permissions" as const]),
    "ready",
  ];
  let index = 0;
  let revision = 0;
  let followed: (now: ModelChoice & TaskChoice) => void = () => {};
  let stopPolling: () => void = () => {};

  /** The steps the choice so far leads through: Demo needs no key and no permission. */
  const planned = (): Step[] => {
    const demo = isDemoModel(choice.model) && route === null;
    return demo ? steps.filter((step) => step === "start" || step === "ready") : steps;
  };
  const isOpen = (step: Step): boolean => {
    if (step === "permissions") return firstMissing(granted) !== null;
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
    return el("div", { class: "progress", "aria-label": fill(t.stepOf, { current: at + 1, total: plan.length }) }, [
      el("span", { class: "dots" }, plan.map((_, i) => el("span", { class: i < at ? "step-mark done" : i === at ? "step-mark on" : "step-mark" }))),
      fill(t.stepProgress, {
        current: at + 1, total: plan.length, label: step === "ready" && connection === "failed" ? t.almostSetTitle : t.stepLabels[step],
      }),
    ]);
  }

  function permissionPage(): HTMLElement[] {
    const pageRevision = revision;
    const page = permissionsPage(api, {
      granted,
      copy: copy(),
      locale: locale(),
      timer,
      buttons: [button(copy().notNow, "", next), ...back()],
      isCurrent: () => pageRevision === revision,
      read: (now) => void (granted = now),
      next: () => advanceFrom(pageRevision),
    });
    stopPolling = page.stop;
    return page.nodes;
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
      error.textContent = reasonOf(failure, locale());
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
      follow: (heard) => (followed = heard),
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
      modelReady = await readyNow(api, choice, modelReady); // the key may have been found by Check again
      advanceFrom(pageRevision);
    }
  }

  function readyPage(): HTMLElement[] {
    const pageRevision = revision;
    const t = copy();
    const startButton = button(t.start, "primary", () => api.close(true));
    const howDemo = el("p", {}, fillParts(t.demoReady, { key: el("kbd", {}, [shortcut]) }));
    if (isDemoModel(choice.model)) {
      return [el("h1", {}, [t.readyTitle]), howDemo, ...noKey(), actions(startButton, ...back())];
    }
    if (connection === "failed") {
      return [
        el("h1", {}, [t.almostSetTitle]),
        el("p", { class: "alert", role: "alert" }, [fill(t.retryConnection, { model: formatModelRef(choice.model) })]),
        actions(button(t.setUpModel, "primary", () => jumpTo(route === null ? "start" : "connect")), button(t.notNow, "", () => api.close(false)), ...back()),
      ];
    }
    const missingKeys = missingParts(granted, modelReady);
    const missing = missingKeys.map((k) => t.missingNames[k]);
    const fixError = el("p", { class: "alert", role: "alert" });
    const fixButtons: HTMLButtonElement[] = [];
    if (missingKeys.includes("accessibility") || missingKeys.includes("screen")) {
      fixButtons.push(button(t.finishPermissions, "primary", () => jumpTo("permissions")));
    }
    if (missingKeys.includes("model")) {
      fixButtons.push(button(t.setUpModel, fixButtons.length === 0 ? "primary" : "", () => jumpTo("start")));
      fixButtons.push(button(t.tryDemoFirst, "", () => void useDemo(endButtons, fixError).then((done) => done && render())));
    }
    const endButtons: HTMLButtonElement[] =
      missingKeys.length === 0 ? [startButton, ...back()] : [...fixButtons, button(t.start, "", () => api.close(true)), ...back()];
    const missingText = listed(missing, locale());
    return [
      el("h1", {}, [missing.length === 0 ? t.readyTitle : t.almostSetTitle]),
      ...(missing.length === 0 ? [firstTask(t)] : [el("p", {}, [fill(mac ? t.almostSetMac : t.almostSetOther, { missing: missingText })])]),
      ...tipsAndInUse(api, shortcut, choice, !modelReady, t, (nextChoice) => void (choice = { ...choice, ...nextChoice })),
      ...noKey(),
      fixError,
      actions(...endButtons),
    ];
  }

  const pages: Record<Step, () => HTMLElement[]> = {
    start: startPage,
    connect: modelPage,
    permissions: permissionPage,
    ready: readyPage,
  };

  /** Whether the model answered; nothing where the page says that it is missing or failed, or that Demo is on. */
  function connectionLine(): HTMLElement[] {
    if (!modelReady || isDemoModel(choice.model) || connection === "failed") return [];
    const model = formatModelRef(choice.model);
    if (connection === "verified") return [el("p", { class: "ok" }, [fill(copy().connectionVerifiedFor, { model })])];
    return [el("p", { class: "hint" }, [fill(copy().uncheckedModel, { model })])];
  }

  /** A model that another window put in use counts here too. */
  function take(now: Kept): void {
    connection = stillTested(connection, choice, now);
    choice = { ...choice, ...now };
    followed(choice);
  }

  followSettings(api, root, () => steps[index] as Step, take, render);

  function render(): void {
    stopPolling();
    stopPolling = () => {};
    revision += 1;
    root.lang = locale();
    const step = steps[index] ?? "ready";
    const brand = el("div", { class: "welcome-brand" }, [
      el("img", { src: "/brand/logo.svg", alt: "", width: "22", height: "22" }),
      el("span", {}, ["openSkydive"]),
    ]);
    const content = pages[step]();
    if (step === "ready") {
      content.splice(1, 0, ...connectionLine());
      const pageRevision = revision;
      onceChanged(readyNow(api, choice, modelReady), modelReady, () => pageRevision === revision, (ready) => {
        modelReady = ready;
        render();
      });
    }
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
  t: OnboardingText,
): { pause: (string | HTMLElement)[]; ask: string } {
  const pause = fillParts(pauseOnInput ? t.pauseTipOn : t.pauseTipOff, { key: el("kbd", {}, ["Esc"]) });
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
    storeKey: async (variable, key, server) => {
      if (variable === "GEMINI_API_KEY") await keepDictation();
      await api.storeKey(variable, key, server);
    },
    saveModel: async (change) => {
      if (change.model.provider === "google") await keepDictation();
      await api.saveModel(change);
    },
  };
}

/** What happens to what the person says; nothing for a voice that could not be read. */
function voiceTip(source: VoiceSource | null, { dictation, platform }: WelcomeApi, t: OnboardingText): string[] {
  if (source === null) return [];
  if (source !== "dictation") return [t.otherVoiceNote];
  if (!dictation) return [];
  return [platform() === "mac" ? t.dictationNoteMac : t.dictationNoteOther];
}

function tips(api: WelcomeApi, shortcut: string, safety: SafetyChoice, source: VoiceSource | null, t: OnboardingText): HTMLElement[] {
  const { pause, ask } = safetyLines(safety, t);
  const lines: (string | HTMLElement)[][] = [
    fillParts(api.voice !== null || api.dictation ? t.pressShortcut.speak : t.pressShortcut.type, { key: el("kbd", {}, [shortcut]) }),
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
  t: OnboardingText,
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

const firstTask = (t: OnboardingText): HTMLElement =>
  el("div", { class: "first-task" }, [el("strong", {}, [t.firstTaskTitle]), el("span", {}, [fill(t.firstTaskBody, { task: t.firstTask })])]);

function button(label: string, kind: string, onClick: () => void): HTMLButtonElement {
  const node = el("button", { type: "button", class: kind ? `btn ${kind}` : "btn" }, [label]);
  node.addEventListener("click", onClick);
  return node;
}

/** A choice on the first page: its name, and what it means. */
function card({ name, about }: { name: string; about: string }, onClick: () => void): HTMLButtonElement {
  const node = el("button", { type: "button", class: "start-card" }, [el("strong", {}, [name]), el("span", {}, [about])]);
  node.addEventListener("click", onClick);
  return node;
}

function actions(...buttons: HTMLElement[]): HTMLElement {
  return el("div", { class: "actions" }, buttons);
}
