// The setup page that connects a model: one button saves what was entered and sends the model one short request.
import { formatModelRef } from "../core/modelRef";
import { PROVIDER_LIST, providerName, type ProviderInfo } from "../core/providers";
import { codesOf, englishOf, reasonOf, wordsOf } from "../core/said";
import { fill, fillParts, textIn, type OnboardingText, type UiLocale } from "../i18n";
import { classifyModelConnection, modelCheckHint, type LocalModelStatus, type ModelConnectionState } from "../settings/api";
import { realtimeInUse, type TaskChoice } from "../settings/inUse";
import { createModelPicker, TASKS_CHANGED, type ModelChoice, type ModelPickerApi } from "../settings/modelPicker";
import { el, setShown, setText } from "../ui/dom";
import { providersFor, ProviderList, type ModelRoute, type ProviderListApi } from "./providerList";

export interface ConnectApi extends ModelPickerApi, ProviderListApi {
  /** Checks the saved model; `online` also sends it one request. */
  checkSetup(online: boolean): Promise<LocalModelStatus[]>;
}

export interface ConnectOptions {
  route: ModelRoute;
  /** Whether each provider says that its key was found, before it is picked. */
  lookForAllKeys: boolean;
  inUse: ModelChoice & TaskChoice;
  locale: UiLocale;
  copy: OnboardingText;
  /** Buttons beside Connect: Not now and Back. */
  skip: HTMLButtonElement;
  back: HTMLButtonElement[];
  /** Whether this page is still the one on screen. */
  isCurrent(): boolean;
  /** `heard` gets the settings each time they are saved, whichever window saved them. */
  follow(heard: (now: ModelChoice & TaskChoice) => void): void;
  saved(choice: ModelChoice): void;
  tested(state: ModelConnectionState): void;
  next(): void;
}

/** What a test found holds for the model that it tested. */
export const stillTested = (found: ModelConnectionState, before: ModelChoice, now: ModelChoice): ModelConnectionState =>
  formatModelRef(before.model) === formatModelRef(now.model) ? found : "not_tested";

const NO_SUCH_MODEL: readonly string[] = ["failed.notAvailable", "failed.notAvailableSaid", "failed.notOffered", "failed.notOfferedSaid"];
const isUnknownModel = ({ name, text }: LocalModelStatus): boolean =>
  name === "model_reply" && (codesOf(text).some((code) => NO_SUCH_MODEL.includes(code)) || /\b404\b|not found/i.test(englishOf(text)));

const KEY_REFUSED: readonly string[] = ["failed.keyRefused", "failed.keyRefusedMac"];
/** The rows about this computer (`desktop_lines` and `packages_line` in src-tauri/src/doctor.rs), which no key changes. */
const ON_LATER_PAGE: readonly string[] = ["accessibility_permission", "screen_recording_permission", "permissions"];
const ON_NO_OTHER_PAGE: readonly string[] = ["desktop_session", "linux_packages"];
const ABOUT_COMPUTER: readonly string[] = [...ON_LATER_PAGE, ...ON_NO_OTHER_PAGE];
/** Whether the key is all that is wrong with the model: its own field can say that. */
function onlyKeyRefused(found: LocalModelStatus[]): boolean {
  const wrong = found.filter(({ name = "", status }) => status !== "ok" && !ABOUT_COMPUTER.includes(name));
  return wrong.length > 0 && wrong.every(({ text }) => codesOf(text).some((code) => KEY_REFUSED.includes(code)));
}

/** Says at the key's field that the provider refused the key, and takes the keyboard there. */
function refusalAt(field: HTMLInputElement, locale: UiLocale) {
  const text = textIn(locale);
  const words = el("span", { class: "key-error", role: "alert" });
  return {
    /** Whether a new key can be pasted there: a server of the person's own may have no field, and a key from the environment wins over one. */
    takesKey: (): boolean => field.closest("[hidden]") === null && !field.disabled,
    show(provider: ProviderInfo): void {
      setText(words, fill(text.onboarding.keyRefusedBy, { provider: providerName(provider, text) }));
      field.after(words);
      field.setAttribute("aria-invalid", "true");
      field.focus();
    },
    hide(): void {
      words.remove();
      field.removeAttribute("aria-invalid");
    },
  };
}

/** What came of Connect, between the fields and the buttons. */
function resultBox({ copy, locale }: ConnectOptions) {
  const status = el("p", { role: "status", "data-part": "verify-status" });
  const rows = el("div", { role: "status", class: "verify-rows" });
  const otherRuns = el("p", { class: "hint warn", "data-part": "active-task-model-note" });
  const node = el("div", { class: "verify-box", hidden: "", "data-part": "model-verify" }, [status, rows, otherRuns]);
  const say = (kind: string, text: string, lines: HTMLElement[]): void => {
    status.className = kind;
    setText(status, text);
    setShown(status, text !== "");
    rows.replaceChildren(...lines);
  };
  const problem = (line: LocalModelStatus): HTMLElement => el("p", { class: "warn" }, [wordsOf(line.text, locale) + modelCheckHint(line, locale)]);
  const verdicts: Record<ModelConnectionState, [kind: string, text: string]> = {
    verified: ["ok", copy.connectionVerifiedFor],
    failed: ["warn", copy.connectionFailedFor],
    not_tested: ["warn", copy.connectionNotTestedFor],
  };
  return {
    node,
    start(inUse: TaskChoice): void {
      const model = formatModelRef(inUse.model);
      const other = realtimeInUse(inUse);
      setShown(otherRuns, other !== null);
      if (other !== null) setText(otherRuns, fill(copy.activeTaskModelDiffers, { activeLabel: other, savedModel: model }));
      setShown(node, true);
      say("hint", fill(copy.savedTesting, { model }), []);
    },
    answered({ model }: TaskChoice, verdict: ModelConnectionState, found: LocalModelStatus[]): void {
      const [kind, text] = verdicts[verdict];
      const wrong = found.filter((line) => line.status !== "ok");
      say(kind, fill(text, { model: formatModelRef(model) }), [
        ...wrong.map(problem),
        ...(model.provider === "ollama" && wrong.some(isUnknownModel) ? [el("p", {}, fillParts(copy.ollamaPull, { command: el("code", {}, [`ollama pull ${model.model}`]) }))] : []),
      ]);
    },
    /** What is wrong with this computer and no other page of the setup says; nothing of the model. */
    besideRefusedKey(found: LocalModelStatus[]): void {
      const wrong = found.filter(({ name = "", status }) => status !== "ok" && ON_NO_OTHER_PAGE.includes(name));
      say("", "", wrong.map(problem));
      setShown(otherRuns, false);
      setShown(node, wrong.length > 0);
    },
    refused: ({ model }: TaskChoice, reason: string): void =>
      say("warn", fill(copy.uncheckedModel, { model: formatModelRef(model) }), [el("p", { class: "warn" }, [reason])]),
  };
}

/** A refused key at its field if the rest of the model is fine and another can be pasted, or else all in the box. */
function showAnswer(box: ReturnType<typeof resultBox>, refusal: ReturnType<typeof refusalAt>, asked: TaskChoice, verdict: ModelConnectionState, found: LocalModelStatus[]): void {
  if (!onlyKeyRefused(found) || !refusal.takesKey()) return box.answered(asked, verdict, found);
  box.besideRefusedKey(found);
  refusal.show(PROVIDER_LIST.find(({ id }) => id === asked.model.provider) as ProviderInfo);
  if (!box.node.hidden) box.node.scrollIntoView({ block: "nearest" });
}

const headings = (copy: OnboardingText): Record<ModelRoute, [title: string, lead: string]> => ({
  cloud: [copy.connectCloudTitle, copy.connectCloudLead],
  own: [copy.connectOwnTitle, copy.connectOwnLead],
});

/** The provider in use where this route offers it, or else the first one. */
function firstProvider(route: ModelRoute, inUse: string): string {
  const offered = providersFor(route).map(({ id }) => id);
  return offered.includes(inUse) ? inUse : (offered[0] as string);
}

export function connectPage(api: ConnectApi, options: ConnectOptions): HTMLElement[] {
  const { copy, locale, route, skip } = options;
  const [title, lead] = headings(copy)[route];
  let inUse = options.inUse;
  /** A new one for each check and edit: a check that answers after either is not shown. */
  let turn = {};
  const result = resultBox(options);
  const goOn = el("button", { type: "button", class: "btn primary", hidden: "" }, [copy.continueBtn]);
  goOn.addEventListener("click", options.next);

  const note = el("p", { class: "hint", "data-part": "connect-note" });
  const picker = createModelPicker(api, {
    startAt: firstProvider(route, inUse.model.provider),
    chooser: new ProviderList(api, route, locale, options.lookForAllKeys),
    inUse,
    tasks: () => inUse,
    arranged: (needs) => setText(note, needs === "key" ? copy.connectNote : needs === "plan" ? copy.connectNotePlan : ""),
    saveLabel: copy.connect,
    result: result.node,
    actions: [goOn, skip, ...options.back],
    saved: (choice) => {
      inUse = { ...inUse, ...choice };
      options.saved(choice);
      void test();
    },
    locale,
  });
  options.follow((now) => {
    inUse = { ...inUse, ...now };
    picker.dispatchEvent(new Event(TASKS_CHANGED));
  });
  const connect = picker.querySelector("button[type=submit]") as HTMLButtonElement;
  const refusal = refusalAt(picker.querySelector("input[type=password]") as HTMLInputElement, locale);

  /** Continue stands in for Connect once the model answered. */
  const showConnected = (on: boolean): void => {
    setShown(goOn, on);
    setShown(connect, !on);
    setShown(skip, !on);
  };

  async function test(): Promise<void> {
    const mine = (turn = {});
    const stale = (): boolean => mine !== turn || !options.isCurrent();
    const asked = inUse;
    refusal.hide();
    result.start(asked);
    connect.disabled = true;
    try {
      const found = await api.checkSetup(true);
      if (stale()) return;
      const verdict = classifyModelConnection(found, true);
      options.tested(stillTested(verdict, asked, inUse));
      showAnswer(result, refusal, asked, verdict, found);
      const connected = verdict === "verified";
      showConnected(connected);
      if (connected) goOn.focus();
      else setText(connect, copy.tryAgain);
    } catch (failure) {
      if (stale()) return;
      options.tested("not_tested");
      result.refused(asked, reasonOf(failure, locale));
    } finally {
      if (mine === turn) connect.disabled = false;
    }
  }

  const edited = (): void => {
    turn = {};
    connect.disabled = false;
    setText(connect, copy.connect);
    setShown(result.node, false);
    refusal.hide();
    showConnected(false);
  };
  picker.addEventListener("input", edited);
  picker.addEventListener("change", edited);
  return [
    el("h1", {}, [title]),
    el("p", {}, [lead]),
    picker,
    note,
  ];
}
