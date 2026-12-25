// The setup page that connects a model: one button saves what was entered and sends the model one short request.
import { formatModelRef } from "../core/modelRef";
import type { OnboardingCopy, UiLocale } from "../core/uiLocale";
import { classifyModelConnection, modelCheckHint, type LocalModelStatus, type ModelConnectionState } from "../settings/api";
import { realtimeInUse, type TaskChoice } from "../settings/inUse";
import { createModelPicker, type ModelChoice, type ModelPickerApi, type ProviderChooser } from "../settings/modelPicker";
import { el, setShown, setText } from "../ui/dom";
import { reasonOf } from "../ui/voiceChecklist";

export interface ConnectApi extends ModelPickerApi {
  /** Checks the saved model; `online` also sends it one request. */
  checkSetup(online: boolean): Promise<LocalModelStatus[]>;
}

export interface ConnectOptions {
  lead: string;
  /** What the provider is picked with, where it is not the plain list. */
  chooser?: ProviderChooser;
  inUse: ModelChoice & TaskChoice;
  locale: UiLocale;
  copy: OnboardingCopy;
  /** Buttons beside Connect: those a connected model makes needless, and Back. */
  skip: HTMLButtonElement[];
  back: HTMLButtonElement[];
  /** Whether this page is still the one on screen. */
  isCurrent(): boolean;
  saved(choice: ModelChoice): void;
  tested(state: ModelConnectionState): void;
  next(): void;
}

/** What came of Connect, between the fields and the buttons. */
function resultBox({ copy, locale }: ConnectOptions) {
  const status = el("p", { role: "status", "data-part": "verify-status" });
  const rows = el("div", { class: "verify-rows" });
  const otherRuns = el("p", { class: "hint warn", "data-part": "active-task-model-note" });
  const node = el("div", { class: "verify-box", hidden: "", "data-part": "model-verify" }, [status, rows, otherRuns]);
  const say = (kind: string, text: string, lines: HTMLElement[]): void => {
    status.className = kind;
    setText(status, text);
    rows.replaceChildren(...lines);
  };
  const verdicts: Record<ModelConnectionState, [kind: string, text: (model: string) => string]> = {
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
      if (other !== null) setText(otherRuns, copy.activeTaskModelDiffers(other, model));
      setShown(node, true);
      say("hint", copy.savedTesting(model), []);
    },
    answered({ model }: TaskChoice, verdict: ModelConnectionState, found: LocalModelStatus[]): void {
      const [kind, text] = verdicts[verdict];
      const wrong = found.filter((line) => line.status !== "ok");
      say(kind, text(formatModelRef(model)), [
        ...wrong.map((line) => el("p", { class: "warn" }, [line.text + modelCheckHint(line, locale)])),
      ]);
    },
    refused: ({ model }: TaskChoice, reason: string): void =>
      say("warn", copy.uncheckedModel(formatModelRef(model)), [el("p", { class: "warn" }, [reason])]),
  };
}

export function connectPage(api: ConnectApi, options: ConnectOptions): HTMLElement[] {
  const { copy, locale, chooser, skip } = options;
  let inUse = options.inUse;
  /** A new one for each check and edit: a check that answers after either is not shown. */
  let turn = {};
  const result = resultBox(options);
  const goOn = el("button", { type: "button", class: "btn primary", hidden: "" }, [copy.continueBtn]);
  goOn.addEventListener("click", options.next);

  const picker = createModelPicker(api, {
    ...(chooser === undefined ? {} : { chooser }),
    inUse,
    saveLabel: copy.connect,
    result: result.node,
    actions: [goOn, ...skip, ...options.back],
    saved: (choice) => {
      inUse = { ...inUse, ...choice };
      options.saved(choice);
      void test();
    },
    locale,
  });
  const connect = picker.querySelector("button[type=submit]") as HTMLButtonElement;

  /** Continue stands in for Connect once the model answered. */
  const showConnected = (on: boolean): void => {
    setShown(goOn, on);
    setShown(connect, !on);
    for (const button of skip) setShown(button, !on);
  };

  async function test(): Promise<void> {
    const mine = (turn = {});
    const stale = (): boolean => mine !== turn || !options.isCurrent();
    result.start(inUse);
    connect.disabled = true;
    try {
      const found = await api.checkSetup(true);
      if (stale()) return;
      const verdict = classifyModelConnection(found, true);
      options.tested(verdict);
      result.answered(inUse, verdict, found);
      const connected = verdict === "verified";
      showConnected(connected);
      if (connected) goOn.focus();
      else setText(connect, copy.tryAgain);
    } catch (failure) {
      if (stale()) return;
      options.tested("not_tested");
      result.refused(inUse, reasonOf(failure));
    } finally {
      if (mine === turn) connect.disabled = false;
    }
  }

  const edited = (): void => {
    turn = {};
    connect.disabled = false;
    setText(connect, copy.connect);
    setShown(result.node, false);
    showConnected(false);
  };
  picker.addEventListener("input", edited);
  picker.addEventListener("change", edited);
  return [
    el("h1", {}, [copy.modelTitle]),
    el("p", {}, [options.lead]),
    picker,
    el("p", { class: "hint" }, [copy.connectNote]),
  ];
}
