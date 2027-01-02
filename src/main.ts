// Starts the view this window was opened for. Wiring only: each part is tested on its own.
import { chosenIn, confirmationSwitches, initialState, isRunning, preferencesIn, voiceActive, type Chosen, type ConfirmLevel, type OverlayState, type SetupGaps } from "./core/overlayState";
import { routeRemote, type RemoteRequest } from "./core/remoteRouter";
import { routeShortcut } from "./core/shortcutRouter";
import type { OverlayMode, VoiceProvider } from "./core/protocol";
import { readable, type Said } from "./core/said";
import { NO_KEY_TROUBLE, type KeyTrouble, type Platform } from "./core/shortcuts";
import { createSettingsView } from "./settings/settingsView";
import type { HistoryItem, LocalModelStatus, Settings } from "./settings/api";
import { chatgpt, openKeyPage, openRepository, tauriSettingsApi } from "./settings/tauriSettingsApi";
import { fakeHistory } from "./transport/fakeHistory";
import { FakeTransport } from "./transport/fakeTransport";
import { tauriVoiceKeeper, tauriVoiceSetup, wanted } from "./transport/tauriVoiceSetup";
import { resolveUiLocale, type UiLocale } from "./i18n";
import { inTauri, listenJson, tauriShell } from "./transport/tauriShell";
import { TauriTransport } from "./transport/tauriTransport";
import { Controller, type LiveTask, type VoiceKeeper } from "./ui/controller";
import { alarmRetry, createAlarmView, type Ringing } from "./ui/alarmView";
import { Tone } from "./ui/tone";
import { createInkView } from "./ui/inkView";
import { createMascotView } from "./ui/mascotView";
import { changed } from "./settings/modelPicker";
import { createWelcomeView, type WelcomeApi } from "./welcome/welcomeView";
import type { KeyStatus } from "./settings/api";
import { attachBarDrag } from "./ui/barDrag";
import { attachChips, createChipView, nameButtons, pageChip } from "./ui/chips";
import { keepBarSized, type Room } from "./ui/barRoom";
import { loadMicOff, saveMicOff } from "./ui/micOff";
import { createShellSync } from "./ui/shellSync";
import { keepPage } from "./ui/keepPage";
import { keyboardNow, PanelKeys, previewShortcuts, shellShortcuts, type ShortcutSource } from "./ui/panelKeys";
import { SetupWatch } from "./ui/setupWatch";
import { TalkReader } from "./ui/talk";
import { createView, PAGE_SEEING } from "./ui/view";
import { CONFIRM_SHEET_ESCAPE } from "./ui/confirmLevel";
import { speechLocale, speechSourceFor, VoiceLink, WebSpeechSource, type VoiceSink } from "./ui/voice";
import type { VoiceSetupApi } from "./ui/voiceChecklist";
import { loadVoiceSound, saveVoiceSound } from "./ui/voiceSound";

const params = new URLSearchParams(location.search);
const root = document.getElementById("root") as HTMLElement;
document.documentElement.dataset["view"] = params.get("view") ?? "bar";
document.documentElement.dataset["shell"] = inTauri() ? "tauri" : "browser";

let taskCount = 0;
const newTaskId = (): string => `task-${Date.now().toString(36)}-${++taskCount}`;

const shortcutSource = (): Promise<ShortcutSource> =>
  inTauri() ? shellShortcuts(tauriShell) : Promise.resolve(previewShortcuts());

const readHistory = async (): Promise<HistoryItem[]> =>
  inTauri() ? ((await tauriShell.invoke("list_history")) as HistoryItem[]) : fakeHistory(Date.now());

/** Where cloud voice is offered in setup and may start with the bar: not on Linux until it is checked on real hardware, nor in the browser preview. */
const voiceSetupOn = (platform: string): VoiceSetupApi | null => (["", "linux"].includes(platform) ? null : tauriVoiceSetup);

const voiceOnOpen = async (platform: string): Promise<VoiceProvider | null> =>
  voiceSetupOn(platform) === null ? null : ((await tauriShell.invoke("voice_on_open")) as VoiceProvider | null);

/** Saves cloud voice as it is left, where it can be set up. */
const voiceKeeperOn = (platform: string): VoiceKeeper | undefined => (voiceSetupOn(platform) === null ? undefined : tauriVoiceKeeper);

const keepMode = async (mode: OverlayMode): Promise<void> => void (await tauriShell.invoke("keep_mode", { mode }));
const modeKeeperOn = (tauri: boolean): typeof keepMode | undefined => (tauri ? keepMode : undefined);

const unreadSettings = async (): Promise<Said | null> => (await tauriShell.invoke("unread_settings")) as Said | null;
const unreadSettingsOn = (tauri: boolean): typeof unreadSettings | undefined => (tauri ? unreadSettings : undefined);

const settingsNow = async (): Promise<Chosen> => chosenIn((await tauriShell.invoke("get_settings")) as Settings);
const settingsNowOn = (tauri: boolean): typeof settingsNow | undefined => (tauri ? settingsNow : undefined);

/** A page before this one may have left the app's own dictation listening, and nothing would show it. */
const endOldDictation = async (tauri: boolean): Promise<void> => void (tauri && (await tauriShell.invoke("voice_stop")));

/** What dictation hears goes to the bar. */
const dictationInto = (bar: () => Controller, redraw: () => void): VoiceSink => ({
  heard: (text) => bar().hear(text),
  sound: () => bar().awaitQuiet(),
  submit: (text) => bar().handle({ type: "submit", text }),
  held: () => {
    bar().handle({ type: "heldWords" });
    redraw();
  },
  ended: redraw,
  resumed: redraw,
});

/** Tells the Settings window when a voice is on or a task runs: its Voice page is locked meanwhile. */
function busyTeller(tauri: boolean): (state: OverlayState) => void {
  let busy: boolean | null = null; // a page loaded again tells anew: the one before may have said yes
  return (state) => {
    const now = voiceActive(state) || isRunning(state.phase);
    if (tauri && now !== busy) void tauriShell.invoke("set_voice_busy", { on: now });
    busy = now;
  };
}

const uiLocaleOf = (settings: Settings | null): UiLocale => resolveUiLocale(settings?.uiLanguage);

const readPermissions: WelcomeApi["permissions"] = () => readable(tauriShell.invoke("permission_status") as ReturnType<WelcomeApi["permissions"]>);

async function startBar(): Promise<void> {
  const tauri = inTauri();
  const settings = tauri ? await tauriShell.invoke("get_settings") as Settings : null;
  const demoForced = tauri && (await tauriShell.invoke("is_forced_demo")) === true;
  const transport = tauri && params.get("fake") !== "1" ? new TauriTransport(tauriShell) : new FakeTransport();
  const keys = await PanelKeys.load(await shortcutSource());
  const platform = tauri ? ((await tauriShell.invoke("platform")) as string) : "";
  const sync = tauri ? createShellSync(tauriShell, platform) : () => {};
  let controller: Controller | null = null;
  document.documentElement.dataset["platform"] = platform;
  // "My language" in Settings, read again when Settings change: listening starts in the language picked then.
  let language = settings?.language;
  const locale = (): string => speechLocale(language, navigator.language);
  await endOldDictation(tauri);
  let uiLocale = uiLocaleOf(settings);
  const speech = await speechSourceFor(platform, tauri ? tauriShell : null, locale, () => uiLocale);
  let voice: VoiceLink | null = null;
  const saveConfirmation = async (level: ConfirmLevel): Promise<void> => {
    if (tauri) {
      await readable(tauriShell.invoke("set_confirmation", { level }));
      return;
    }
    // The browser preview has no settings file: keep the choice in the page's state.
    if (controller !== null) controller.handle({ type: "setPreferences", chosen: { sharing: controller.current.sharing, ...confirmationSwitches(level) } });
  };
  const show = createView(
    root,
    (intent) => controller?.handle(intent),
    () => keys.labels(keyboardNow(document)),
    {
      get available() {
        return speech.available;
      },
      get name() {
        return speech.name;
      },
      get reason() {
        return speech.reason ?? null;
      },
      get stopped() {
        return speech.stopped ?? null;
      },
      get held() {
        return voice?.held ?? null;
      },
      onDevice: speech.onDevice,
    },
    readHistory,
    PAGE_SEEING,
    openRepository,
    saveConfirmation,
    (open) => {
      if (tauri) void tauriShell.invoke("set_confirm_sheet_open", { open });
    },
  );
  const redraw = (): void => {
    if (controller !== null) show(controller.current);
  };
  voice = new VoiceLink(speech, dictationInto(() => controller as Controller, redraw));
  const tellBusy = busyTeller(tauri);
  let talk: Pick<TalkReader, "settings" | "drawn"> = { settings: () => {}, drawn: () => {} };
  let setup: Pick<SetupWatch, "read" | "drawn"> = { read: () => {}, drawn: () => {} };
  const render = (state: OverlayState): void => {
    // First, so the panel says what dictation does now.
    voice.update(state);
    show(state);
    sync(state);
    tellBusy(state);
    talk.drawn(state);
    saveMicOff(sessionStorage, state);
    setup.drawn(state);
  };
  controller = new Controller({
    transport,
    render,
    clock: () => Date.now(),
    newTaskId,
    openPane: (pane) => void tauriShell.invoke("open_settings", { pane }),
    openWelcome: () => void tauriShell.invoke("open_welcome"),
    useDemo: async () => void (await tauriShell.invoke("use_demo_model")),
    declineRemote: (request) => void tauriShell.invoke("remote_declined", { request }),
    answerMode: (request, refusal) => void tauriShell.invoke("remote_mode_answered", { request, refusal }),
    getReady: () => transport.send({ type: "get_ready" }),
    voiceOnOpen: () => voiceOnOpen(platform),
    dictationHears: () => (voice as VoiceLink).hearing,
    keepVoice: voiceKeeperOn(platform),
    preferences: { talkRead: !tauri, ...preferencesIn(settings), demoForced, voiceSound: loadVoiceSound(localStorage), ...loadMicOff(sessionStorage) },
    keepMode: modeKeeperOn(tauri),
    saveVoiceSound: (on) => saveVoiceSound(localStorage, on),
    unreadSettings: unreadSettingsOn(tauri),
    settingsNow: settingsNowOn(tauri),
  });
  const active = controller;
  if (tauri) {
    setup = new SetupWatch(
      { gaps: () => tauriShell.invoke("setup_gaps") as Promise<SetupGaps | null>, permissions: readPermissions },
      (gaps) => active.setSetupGaps(gaps),
    );
    void listenJson<null>("voice-wanted", () => active.wantVoice());
    talk = new TalkReader(tauriVoiceSetup, settings as Settings, voiceSetupOn(platform) !== null, (picked) => active.setTalk(picked));
    listenJson<Settings>("settings-changed", (next) => {
      uiLocale = uiLocaleOf(next);
      if (next.language !== language) {
        language = next.language;
        // Listening may work in one language and not in another: the mic's state is asked again.
        void (speech.refresh?.() ?? Promise.resolve()).then(() => {
          voice?.relisten(active.current);
          redraw();
        });
      }
      active.handle({ type: "setPreferences", chosen: chosenIn(next) });
      talk.settings(next);
      void keys.reload().then(() => show(active.current));
      void active.tellUnreadSettings();
      setup.read();
    });
    void active.tellUnreadSettings();
    const hearTrouble = (trouble: KeyTrouble | null): void => {
      keys.trouble = trouble ?? NO_KEY_TROUBLE;
      active.setKeyTrouble(keys.trouble);
    };
    void listenJson<KeyTrouble>("key-trouble", hearTrouble).then(async () => hearTrouble((await tauriShell.invoke("key_trouble")) as KeyTrouble | null));
  }
  // Panel keys reach this window only while it has the keyboard; the global ones come as "shortcut" events.
  window.addEventListener("keydown", (event) => keys.press(event, active));
  window.addEventListener("keyup", (event) => keys.release(event));
  window.addEventListener("blur", () => keys.forget());
  // The buttons name only keys that work, which changes with the keyboard. Drawn once the event is over: drawing moves the focus.
  const nameKeys = (): void => queueMicrotask(redraw);
  for (const type of ["focus", "blur"]) window.addEventListener(type, nameKeys);
  for (const type of ["focusin", "focusout"]) root.addEventListener(type, nameKeys);

  if (tauri) {
    nameButtons(root, platform, tauriShell, (told) => void listenJson<[number, number] | null>("bar-pointer", told));
    // Other agents' requests wait in the app until this listens (a bar never shown may not have run yet, on Linux).
    void Promise.all([
      listenJson<RemoteRequest>("remote", (request) => {
        for (const intent of routeRemote(request, active.current, document.hasFocus())) active.handle(intent);
      }),
      listenJson<LiveTask>("live-task", (task) => active.pickUp(task)),
      // The person started the app again while it runs (Windows and Linux): an open bar stays open.
      listenJson<null>("open-bar", () => active.handle({ type: "open" })),
    ])
      .then(() => tauriShell.invoke("bar_listening"))
      // Held requests then stay in the app and are never sent (none older than 5 s is): their clients stop waiting
      // on their own, and nothing starts late.
      .catch((error: unknown) => console.error("openSkydive: the bar could not listen for other agents", error));
    tauriShell.listen("shortcut", (action) => {
      if (action === "confirm-sheet-escape") {
        window.dispatchEvent(new Event(CONFIRM_SHEET_ESCAPE));
        return;
      }
      const intent = routeShortcut(action, active.current);
      if (intent !== null) active.handle(intent);
    });
    attachBarDrag(root, tauriShell, (run) => requestAnimationFrame(run));
    keepBarSized(root, {
      shell: tauriShell,
      page: window,
      schedule: (run) => requestAnimationFrame(run),
      hearRoom: (told) => void listenJson<Room>("bar-room", told),
      redraw,
    });
  } else {
    attachChips(root, pageChip(root));
    window.addEventListener("keydown", (event) => {
      if (event.altKey && event.code === "Space") {
        event.preventDefault();
        active.toggle();
      }
    });
    active.toggle();
  }
}

function startInk(): void {
  const show = createInkView(root);
  listenJson<OverlayState>("overlay-state", show);
}

function startChip(): void {
  listenJson<string>("chip", createChipView(document.body));
}

async function startAlarm(): Promise<void> {
  let locale = uiLocaleOf(null);
  try {
    locale = uiLocaleOf((await tauriShell.invoke("get_settings")) as Settings);
  } catch (error) {
    console.error("Could not read the alarm language", error);
  }
  await listenJson<Settings>("settings-changed", (next) => void (locale = uiLocaleOf(next)))
    .catch((error: unknown) => console.error("Could not watch the alarm language", error));
  const show = createAlarmView(root, {
    answer: (answer, revision) => tauriShell.invoke("answer_alarm", { answer, revision }),
    tone: new Tone(),
    locale: () => locale,
    now: () => new Date(),
  });
  let listening = false;
  let latest: object;
  async function refresh(): Promise<void> {
    const attempt = {};
    latest = attempt;
    try {
      if (!listening) {
        await listenJson<null>("ringing", refresh);
        listening = true;
      }
      const current = (await tauriShell.invoke("ringing")) as Ringing;
      if (attempt !== latest) return;
      root.querySelector(".alarm-retry")?.remove();
      show(current);
    } catch (error) {
      console.error("Could not read the alarm window", error);
      if (attempt !== latest || root.querySelector(".alarm-retry")) return;
      alarmRetry(root, locale, refresh);
    }
  }
  await refresh();
}

function startMascot(): void {
  const show = createMascotView(root, tauriShell, (run) => requestAnimationFrame(run));
  show(initialState());
  listenJson<OverlayState>("overlay-state", show);
}

async function startSettings(): Promise<void> {
  const platform = (await tauriShell.invoke("platform")) as Platform;
  const settings = (await tauriShell.invoke("get_settings")) as Settings;
  const speech = await speechSourceFor(platform, tauriShell, () => speechLocale(settings.language, navigator.language), () => uiLocaleOf(settings));
  const pane = params.get("pane");
  const view = await createSettingsView(root, tauriSettingsApi(platform), pane === null ? "models" : pane, speech.available, speech.why, speech.onDevice);
  listenJson<string>("show-pane", (pane) => void view.show(pane));
  listenJson<Settings>("settings-changed", (next) => view.update(next));
  await listenJson<boolean>("voice-busy", (on) => view.voiceBusy(on));
  view.voiceBusy((await tauriShell.invoke("voice_busy")) === true);
}

async function startWelcome(): Promise<void> {
  const platform = (await tauriShell.invoke("platform")) as Platform;
  await createWelcomeView(root, {
    platform: () => platform,
    permissions: readPermissions,
    openGuide: async () => void (await readable(tauriShell.invoke("open_permission_guide"))),
    resetPermission: async (permission) => void (await readable(tauriShell.invoke("reset_permission", { permission }))),
    choice: async () => (await tauriShell.invoke("get_settings")) as Settings,
    keyStatus: async (provider, server) => (await tauriShell.invoke("key_status", { provider, server })) as KeyStatus,
    storeKey: async (variable, key, server) => void (await readable(tauriShell.invoke("store_key", { variable, key, server }))),
    saveModel: async (change) => {
      const settings = (await tauriShell.invoke("get_settings")) as Settings;
      await readable(tauriShell.invoke("save_settings", { settings: { ...settings, ...changed(settings, change) } }));
    },
    openKeyPage,
    openRepository,
    chatgpt,
    watchSettings: (changed) => void listenJson("settings-changed", changed),
    openShortcut: async () => ((await tauriShell.invoke("get_bindings")) as Record<string, string>)["toggle"] ?? "Alt+Space",
    openKeyTrouble: async () => ((await tauriShell.invoke("key_trouble")) as KeyTrouble | null)?.open ?? null,
    voice: voiceSetupOn(platform),
    recheckKeys: async () => void (await tauriShell.invoke("recheck_keys")),
    checkSetup: (online) => readable(tauriShell.invoke("check_model_setup", { online }) as Promise<LocalModelStatus[]>),
    dictation: platform === "mac" || new WebSpeechSource().available,
    close: (open) => void tauriShell.invoke("close_welcome", { open: open === true }),
  });
}

const views: Record<string, () => void | Promise<void>> = {
  bar: startBar,
  ink: startInk,
  chip: startChip,
  alarm: startAlarm,
  mascot: startMascot,
  settings: startSettings,
  welcome: startWelcome,
};
if (import.meta.env.PROD) keepPage(window);
void (views[params.get("view") ?? "bar"] ?? startBar)();
