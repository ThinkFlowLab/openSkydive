// The first-run window: one page per missing permission, one for the model and its key, then how to start.
// Windows and Linux need no permission. There the model page always shows, with where each key was found, and the last
// page says how the agent works.
// Pages that are already done are left out, and a permission page moves on by itself once
// the permission is turned on in System Settings.
import { DEMO_MODEL, formatModelRef, isDemoModel } from "../core/modelRef";
import { keysLabel, type Platform } from "../core/shortcuts";
import { onboardingCopy, resolveUiLocale, type OnboardingCopy, type UiLocale } from "../core/uiLocale";
import { modelCheckHint, classifyModelConnection, type ModelConnectionState, type LocalModelStatus, type Settings, type TaskModel } from "../settings/api";
import { inUseNote, type TaskChoice } from "../settings/inUse";
import { createModelPicker, isReady, type ModelChoice, type ModelPickerApi } from "../settings/modelPicker";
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

/** Safety and locale preferences shown in the welcome summary when known; omitted defaults match app defaults. */
export type SafetyChoice = Partial<Pick<Settings, "pauseOnInput" | "confirmRisky" | "confirmAll" | "language">>;

/** Everything the welcome window needs from the core. */
export interface WelcomeApi extends ModelPickerApi {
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
  /** Sets cloud voice up, or null where it does not run. */
  voice: VoiceSetupApi | null;
  /** Offers Streaming on the voice page, or null where setup leaves it to Settings. */
  streaming: StreamingApi | null;
  /** The voice the person picked, or null: their keys decide it then. */
  voicePicked(): Promise<VoiceSource | null>;
  /** Looks again for keys in the person's environment variables. */
  recheckKeys(): Promise<void>;
  /** Reuses Settings' setup check (`online=false` local only; `online=true` live connection probe on explicit click). */
  checkSetup?(online: boolean): Promise<LocalModelStatus[]>;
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
type Step = PermissionStep | "model" | "voice" | "ready";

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
    // Demo needs neither permission, so it is not blocked when the helper is not set up.
    granted =
      mac && !isDemoModel(choice.model) ? await api.permissions() : { accessibility: true, screen: true };
  } catch (error) {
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
  const back = (): HTMLButtonElement[] => (previousIndex(index) === null ? [] : [button(copy().back, "", () => go(-1))]);

  function progress(step: Step): HTMLElement {
    const t = copy();
    return el("div", { class: "progress", "aria-label": `Step ${index + 1} of ${steps.length}` }, [
      el("span", { class: "dots" }, steps.map((_, i) => el("span", { class: i === index ? "dot on" : i < index ? "dot past" : "dot" }))),
      t.stepProgress(index + 1, steps.length, step === "ready" && connection === "failed" ? t.almostSetTitle : t.stepLabel(step)),
    ]);
  }

  function permissionPage(step: PermissionStep): HTMLElement[] {
    const pageRevision = revision;
    const t = copy();
    const page = permissionCopy(step, t);
    const status = el("p", { class: "status", role: "status" }, [el("span", { class: "spinner" }), t.waitingFor(page.name)]);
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

  function modelPage(): HTMLElement[] {
    const pageRevision = revision;
    const t = copy();
    const error = el("p", { class: "alert", role: "alert" });
    const verifyBox = el("div", { class: "verify-box", "data-part": "model-verify", hidden: "" });
    const verifyStatus = el("p", { role: "status", "data-part": "verify-status" });
    const activeModelNote = el("p", { class: "hint warn", "data-part": "active-task-model-note", hidden: "" });
    const verifyRows = el("div", { class: "verify-rows" });
    const verifyTarget = el("p", { class: "hint", "data-part": "verify-target" });
    const testBtn = button(t.testConnection, "", () => void runVerify(true));
    const continueBtn = button(t.continueBtn, "primary", () => advanceFrom(pageRevision));
    verifyBox.append(verifyStatus, activeModelNote, verifyRows, verifyTarget, actions(testBtn, continueBtn));
    let verifyRev = 0;

    const activeTaskModelName = (taskModel: TaskModel): string =>
      taskModel === "gemini-live" ? "Streaming (Gemini Live)" : taskModel === "qwen-omni" ? "Qwen Omni" : formatModelRef(choice.model);

    const syncVerifyTarget = (): void => {
      const savedRef = formatModelRef(choice.model);
      setText(verifyTarget, t.testConnectionTarget(savedRef));
      const differs = choice.taskModel !== "configured" && !isDemoModel(choice.model);
      setShown(activeModelNote, differs);
      setText(activeModelNote, differs ? t.activeTaskModelDiffers(activeTaskModelName(choice.taskModel), savedRef) : "");
    };

    async function runVerify(online: boolean): Promise<void> {
      const check = api.checkSetup;
      if (check === undefined) return;
      const currentVerify = ++verifyRev;
      const modelText = formatModelRef(choice.model);
      syncVerifyTarget();
      testBtn.disabled = continueBtn.disabled = true;
      verifyStatus.className = "hint";
      verifyStatus.dataset["connection"] = "not_tested";
      setText(verifyStatus, t.checking);
      verifyRows.replaceChildren();
      try {
        const rows = await check(online);
        if (pageRevision !== revision || currentVerify !== verifyRev) return;
        const verdict = classifyModelConnection(rows, online);
        verifyStatus.dataset["connection"] = verdict;
        if (online) {
          if (verdict !== "not_tested" || connection !== "failed") connection = verdict;
          verifyStatus.className = verdict === "verified" ? "ok" : "warn";
          setText(
            verifyStatus,
            verdict === "verified"
              ? t.connectionVerifiedFor(modelText)
              : verdict === "failed"
                ? t.connectionFailedFor(modelText)
                : t.connectionNotTestedFor(modelText),
          );
        } else {
          verifyStatus.className = rows.some((row) => row.status === "missing") ? "warn" : "ok";
          setText(verifyStatus, `${modelText} · ${t.savedCheckPrompt}`);
        }
        verifyRows.replaceChildren(
          ...rows.map((row) => {
            const { name, status, text } = row;
            const label = status === "ok" ? t.localCheckOk : status === "missing" ? t.localCheckActionNeeded : t.localCheckWarn;
            const hint = modelCheckHint(row, locale());
            return el("p", { class: status === "ok" ? "ok" : "warn", ...(name === undefined ? {} : { "data-row": name }) }, [
              `${label} · ${text}${hint}`,
            ]);
          }),
        );
      } catch (failure) {
        if (pageRevision !== revision || currentVerify !== verifyRev) return;
        if (online) connection = "failed";
        verifyStatus.dataset["connection"] = "failed";
        verifyStatus.className = "alert";
        setText(verifyStatus, failure instanceof Error ? failure.message : String(failure));
      } finally {
        if (pageRevision === revision && currentVerify === verifyRev) {
          testBtn.disabled = continueBtn.disabled = false;
        }
      }
    }

    const remember = (saved: ModelChoice): void => {
      if (connection !== "failed" || formatModelRef(saved.model) !== formatModelRef(choice.model) ||
          saved.customAddress !== choice.customAddress) connection = "not_tested";
      choice = { ...choice, ...saved };
      modelReady = true;
    };
    const chosen = (saved: ModelChoice): void => {
      remember(saved);
      advanceFrom(pageRevision);
    };
    const savedForVerify = (saved: ModelChoice): void => {
      remember(saved);
      verifyBox.hidden = false;
      void runVerify(false);
    };
    const demo = button(t.useDemo, "", () => void chooseDemo());
    const list = mac ? {} : { chooser: new ProviderList(api, locale()) };
    const skip = button(t.notNow, "", () => void skipped());
    const backButtons = back();
    const picker = createModelPicker(api, {
      inUse: choice,
      saveLabel: t.saveAndContinue,
      ...(api.checkSetup === undefined ? {} : { secondarySave: { label: t.saveAndVerify, saved: savedForVerify } }),
      actions: [demo, skip, ...backButtons],
      saved: chosen,
      locale: locale(),
      ...list,
    });
    const pickerFields = picker.querySelector("fieldset");
    let actionBusy = false;
    const lockModelActions = (on: boolean): void => {
      actionBusy = on;
      if (pickerFields !== null) pickerFields.disabled = on;
      demo.disabled = on;
      skip.disabled = on;
      for (const b of backButtons) b.disabled = on;
      testBtn.disabled = on;
      continueBtn.disabled = on;
    };
    async function chooseDemo(): Promise<void> {
      if (actionBusy || pickerFields?.disabled) return;
      lockModelActions(true);
      error.textContent = "";
      try {
        await api.saveModel({ model: DEMO_MODEL });
        if (pageRevision !== revision) return;
        chosen({ ...choice, model: DEMO_MODEL });
      } catch (failure) {
        if (pageRevision !== revision) return;
        lockModelActions(false);
        error.textContent = failure instanceof Error ? failure.message : String(failure);
      }
    }
    async function skipped(): Promise<void> {
      if (actionBusy || pickerFields?.disabled) return;
      lockModelActions(true);
      try {
        // The key may have been found by Check again.
        if (!mac && !isDemoModel(choice.model)) {
          modelReady = await api.keyStatus(choice.model.provider).then((status) => isReady(choice, status), () => modelReady);
        }
        if (pageRevision !== revision) return;
        advanceFrom(pageRevision);
      } finally {
        if (pageRevision === revision) lockModelActions(false);
      }
    }
    const clearVerify = (): void => {
      verifyRev += 1;
      verifyBox.hidden = true;
    };
    picker.addEventListener("input", clearVerify);
    picker.addEventListener("change", clearVerify);
    return [
      el("h1", {}, [t.modelTitle]),
      el("p", {}, [mac ? t.modelLeadMac : t.modelLeadOther]),
      el("p", { class: "recommended-note", "data-part": "recommended-note" }, [t.recommendedModelNote]),
      picker,
      verifyBox,
      error,
      el("p", { class: "hint" }, [t.demoHint]),
    ];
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
        actions(button(t.setUpModel, "primary", () => jumpTo("model")), button(t.notNow, "", () => api.close(false)), ...back()),
      ];
    }
    const missingKeys: ("accessibility" | "screen" | "model")[] = [
      ...(granted.accessibility ? [] : ["accessibility" as const]),
      ...(granted.screen ? [] : ["screen" as const]),
      ...(modelReady ? [] : ["model" as const]),
    ];
    const missing = missingKeys.map((k) => t.missingNames[k]);
    const fixError = el("p", { class: "alert", role: "alert" });
    const fixButtons: HTMLButtonElement[] = [];
    let demoBusy = false;
    const setReadyBusy = (on: boolean): void => {
      demoBusy = on;
      for (const b of endButtons) b.disabled = on;
    };
    if (missingKeys.includes("accessibility") || missingKeys.includes("screen")) {
      const firstPerm = missingKeys.includes("accessibility") ? "accessibility" : "screen";
      fixButtons.push(button(t.finishPermissions, "primary", () => jumpTo(firstPerm)));
    }
    if (missingKeys.includes("model")) {
      fixButtons.push(button(t.setUpModel, fixButtons.length === 0 ? "primary" : "", () => jumpTo("model")));
      const demoBtn = button(t.tryDemoFirst, "", () => void switchToDemo());
      async function switchToDemo(): Promise<void> {
        if (demoBusy) return;
        setReadyBusy(true);
        fixError.textContent = "";
        try {
          await api.saveModel({ model: DEMO_MODEL });
          if (pageRevision !== revision) return;
          choice = { ...choice, model: DEMO_MODEL };
          modelReady = true;
          render();
        } catch (failure) {
          if (pageRevision !== revision) return;
          setReadyBusy(false);
          fixError.textContent = failure instanceof Error ? failure.message : String(failure);
        }
      }
      fixButtons.push(demoBtn);
    }
    const endButtons: HTMLButtonElement[] =
      missingKeys.length === 0 ? [startButton, ...back()] : [...fixButtons, button(t.start, "", () => api.close(true)), ...back()];
    if (!mac) {
      return howItWorks(api, shortcut, choice, missing, endButtons, fixError, t, (nextChoice) => {
        choice = { ...choice, ...nextChoice };
      });
    }
    const macTips = macSafetyTips(shortcut, choice, t);
    const inUse = inUseNow(api, !modelReady, () => macTips.node.isConnected, (nextChoice) => {
      choice = { ...choice, ...nextChoice };
      macTips.draw(nextChoice);
    });
    if (missing.length === 0) {
      return [el("h1", {}, [t.readyTitle]), macTips.node, ...inUse, actions(...endButtons)];
    }
    return [
      el("h1", {}, [t.almostSetTitle]),
      el("p", {}, [t.almostSetMac(missing.join(t.missingJoiner))]),
      macTips.node,
      ...inUse,
      fixError,
      actions(...endButtons),
    ];
  }

  const pages: Record<Step, () => HTMLElement[]> = {
    accessibility: () => permissionPage("accessibility"),
    screen: () => permissionPage("screen"),
    model: modelPage,
    voice: () => {
      const pageRevision = revision;
      const t = copy();
      return voicePage(
        api.voice as VoiceSetupApi,
        () => api.voicePicked(),
        api.streaming,
        withoutCloud(api, t),
        () => advanceFrom(pageRevision),
        () => pageRevision === revision,
        back(),
        locale() === "zh-CN",
        t,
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
    const content = pages[step]();
    if (step === "ready" && modelReady && !isDemoModel(choice.model) && connection !== "failed" && api.checkSetup) {
      const t = copy();
      const model = formatModelRef(choice.model);
      const verified = connection === "verified";
      content.splice(1, 0, el("p", { class: verified ? "ok" : "hint" }, [
        verified ? t.connectionVerifiedFor(model) : t.uncheckedModel(model),
      ]));
    }
    root.replaceChildren(el("main", { class: "welcome" }, [brand, progress(step), ...content]));
    document.documentElement.scrollTop = 0;
    root.querySelector<HTMLElement>("select")?.focus();
  }

  render();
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

/** Mac quick-start tips that match the person's effective safety settings. */
function macSafetyTips(shortcut: string, initial: SafetyChoice, t: OnboardingCopy): { node: HTMLElement; draw: (next: SafetyChoice) => void } {
  const node = el("ul", { class: "how", "data-part": "mac-tips" });
  const draw = (safety: SafetyChoice): void => {
    const { pause, ask } = safetyLines(safety, t);
    node.replaceChildren(
      el("li", {}, [t.pressShortcutPrefix, el("kbd", {}, [shortcut]), t.pressShortcutSuffix(true)]),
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
  error: HTMLElement,
  t: OnboardingCopy,
  onChoice: (next: ModelChoice & TaskChoice & SafetyChoice) => void,
): HTMLElement[] {
  const talks = api.voice !== null || api.dictation;
  const voice = api.voice === null ? t.linuxVoiceNote : t.otherVoiceNote;
  const list = el("ul", { class: "how" });
  const draw = (safety: SafetyChoice): void => {
    const { pause, ask } = safetyLines(safety, t);
    const lines: (string | HTMLElement)[][] = [
      [t.pressShortcutPrefix, el("kbd", {}, [shortcut]), t.pressShortcutSuffix(talks)],
      pause,
      [ask],
      [voice],
      [t.trayKeyNote],
    ];
    list.replaceChildren(...lines.map((line) => el("li", {}, line)));
  };
  draw(initial);
  const inUse = inUseNow(api, missing.length > 0, () => list.isConnected, (next) => {
    onChoice(next);
    draw(next);
  });
  const gap = t.almostSetOther(missing.join(t.missingJoiner));
  return [
    el("h1", {}, [missing.length === 0 ? t.howItWorksTitle : t.almostSetTitle]),
    ...(missing.length === 0 ? [] : [el("p", {}, [gap])]),
    list,
    ...inUse,
    error,
    actions(...buttons),
  ];
}

const voiceStep = (api: WelcomeApi): Step[] => (api.voice === null ? [] : ["voice"]);

const VOICES: CloudSource[] = [CLOUD_SOURCES.gemini, CLOUD_SOURCES.openai, CLOUD_SOURCES.openrouter, CLOUD_SOURCES.qwen];

function voiceOption(value: string, title: string, about: string, badge?: string): { box: HTMLInputElement; node: HTMLElement } {
  const box = el("input", { type: "radio", name: "voice", value });
  const parts: HTMLElement[] = [box, el("strong", {}, [title]), el("span", { class: "hint" }, [about])];
  if (badge !== undefined) parts.push(el("span", { class: "recommended-badge" }, [badge]));
  return { box, node: el("label", { class: "voice-option" }, parts) };
}

/** The choice that keeps cloud voice off: its name, and what happens to what the person says. */
function withoutCloud(api: WelcomeApi, t: OnboardingCopy): [title: string, about: string] {
  if (!api.dictation) return [t.typingTitle, t.typingAbout];
  const about = api.platform() === "mac" ? t.dictationAboutMac : t.dictationAboutOther;
  return [t.dictationTitle, about];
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
  zh: boolean,
  t: OnboardingCopy,
): HTMLElement[] {
  const dictation = voiceOption("dictation", free[0], free[1], t.recommendedBadge);
  const cloud = voiceOption("cloud", t.cloudVoiceTitle, t.cloudVoiceAbout);
  const stream = voiceOption("streaming", t.streamingTitle, t.streamingAbout);
  const list = el("select", { "aria-label": "Voice provider" }, VOICES.map(({ id, label }) => el("option", { value: id }, [label])));
  const goes = el("p", { class: "hint" });
  const error = el("p", { class: "alert", role: "alert" });
  let busy = false;
  const save = button(t.saveAndContinue, "primary", () => void keep());
  const skip = button(t.notNow, "", () => void leave());
  const checklist = new VoiceChecklist(keptOnSave(api), () => void (save.disabled = busy || checklist.ready !== true), () => {}, zh);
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
      ? zh ? "即使打字执行，Google 也会收到请求、窗口文字和截图。每次打开面板时还会收到语音。" : "For typed tasks too, Google gets your request, window text and screenshots. It gets your speech whenever you open the bar."
      : zh ? (picked().id === "gemini" ? "每次打开面板时 Gemini 都会接收你的语音。" : `开启后，语音将发送给 ${picked().maker}。`) : speechGoes(picked()));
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
      save.disabled = busy;
      draw();
    });
  }
  dictation.box.checked = true;
  draw();
  void Promise.all([api.chosen(), streaming === null ? false : streaming.chosen()]).then(([kept, on]) => {
    if (busy || !isCurrent() || clicked !== null || (kept === "dictation" && !on)) return;
    (on ? stream : cloud).box.checked = true;
    if (VOICES.some(({ id }) => id === kept)) list.value = kept;
    else if (!on) {
      // Settings-only providers must not be replaced just by reopening Setup.
      cloud.box.checked = false;
      save.disabled = true;
      return;
    }
    draw();
  }, () => {}); // Unread, the page starts on dictation, where the person can pick.
  return [
    el("h1", {}, [t.voiceTitle]),
    el("p", {}, [streaming === null ? t.voiceLeadNoStream : t.voiceLeadWithStream]),
    el("p", { class: "hint", "data-part": "voice-optional-note" }, [t.voiceOptionalNote]),
    fields, error,
    actions(save, skip, ...back),
  ];
}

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

function actions(...buttons: HTMLElement[]): HTMLElement {
  return el("div", { class: "actions" }, buttons);
}
