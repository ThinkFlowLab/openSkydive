// The models the person connected: the one in use, and the others with a button to switch to each.
import { isDemoModel, type ModelRef } from "../core/modelRef";
import { PROVIDER_LIST } from "../core/providers";
import { onboardingCopy, resolveUiLocale } from "../core/uiLocale";
import { el } from "../ui/dom";
import type { Settings } from "./api";
import { realtimeInUse, tasksInUse } from "./inUse";
import type { Change, Draw } from "./storedSettings";

export interface SavedModelsDeps {
  follow: (draw: Draw) => void;
  /** Saves a change, and says why beside `control` when it was refused; false then. */
  save(change: Change, control: HTMLElement): Promise<boolean>;
  /** Called once another model is in use. */
  switched(): Promise<void>;
}

const sameModel = (a: ModelRef, b: ModelRef): boolean => a.provider === b.provider && a.model === b.model;

function nameOf({ provider, model }: ModelRef): string {
  const listed = PROVIDER_LIST.find(({ id }) => id === provider);
  return `${listed === undefined ? provider : listed.name} · ${model}`;
}

export function savedModels({ follow, save, switched }: SavedModelsDeps): HTMLElement {
  const node = el("div", { class: "saved-models", "data-part": "saved-models" });
  async function use(model: ModelRef, control: HTMLElement): Promise<void> {
    // In Private mode the live model waits, and comes back afterwards.
    const change: Change = (now) => ({ model, ...(now.privateMode ? {} : { taskModel: "configured" }) });
    if (await save(change, control)) await switched();
  }
  async function remove(model: ModelRef, control: HTMLElement): Promise<void> {
    await save((now) => ({ savedModels: now.savedModels.filter((each) => !sameModel(each, model)) }), control);
  }
  const action = (label: string, model: ModelRef, run: (model: ModelRef, control: HTMLElement) => Promise<void>): HTMLButtonElement => {
    const button = el("button", { type: "button", class: "btn", "aria-label": `${label} ${nameOf(model)}` }, [label]);
    button.addEventListener("click", () => void run(model, button));
    return button;
  };
  follow((now: Settings) => {
    const copy = onboardingCopy(resolveUiLocale(now.uiLanguage));
    const live = realtimeInUse(now) !== null;
    const inUse = isDemoModel(now.model) ? copy.demoCard[0] : live ? tasksInUse(now) : nameOf(now.model);
    // With a live model on, the configured one waits: it is offered like the others.
    const waiting = live && !isDemoModel(now.model) ? [now.model] : [];
    const others = [...waiting, ...now.savedModels.filter((each) => !sameModel(each, now.model))];
    node.replaceChildren(
      el("h3", {}, [copy.modelInUse]),
      el("div", { class: "saved-model on" }, [el("strong", {}, [inUse])]),
      ...(others.length === 0 ? [] : [el("h3", {}, [copy.otherModels])]),
      ...others.map((model) =>
        el("div", { class: "saved-model" }, [
          el("strong", {}, [nameOf(model)]),
          action(copy.useModel, model, use),
          ...(sameModel(model, now.model) ? [] : [action(copy.removeModel, model, remove)]),
        ]),
      ),
    );
  });
  return node;
}
