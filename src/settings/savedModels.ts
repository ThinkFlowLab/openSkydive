// The models the person connected: the one in use, and the others with a button to switch to each.
import { isDemoModel } from "../core/modelRef";
import { PROVIDER_LIST, providerName } from "../core/providers";
import { resolveUiLocale, textIn, type UiText } from "../i18n";
import { el } from "../ui/dom";
import type { SavedModel, Settings } from "./api";
import { realtimeInUse, tasksInUse } from "./inUse";
import type { Change, Draw } from "./storedSettings";

export interface SavedModelsDeps {
  follow: (draw: Draw) => void;
  /** Saves a change, and says why beside `control` when it was refused; false then. */
  save(change: Change, control: HTMLElement): Promise<boolean>;
  /** Called once another model is in use. */
  switched(): Promise<void>;
}

const hasOwnAddress = (provider: string): boolean => PROVIDER_LIST.some(({ id, address }) => id === provider && address === null);

const sameModel = (a: SavedModel, b: SavedModel): boolean => a.provider === b.provider && a.model === b.model && a.address === b.address;

/** The model in use as the list has it. */
function modelInUse({ model, customAddress }: Settings): SavedModel {
  return hasOwnAddress(model.provider) && customAddress !== null ? { ...model, address: customAddress } : model;
}

function nameOf({ provider, model }: SavedModel, text: UiText): string {
  const listed = PROVIDER_LIST.find(({ id }) => id === provider);
  return `${listed === undefined ? provider : providerName(listed, text)} · ${model}`;
}

/** Which server a custom model is on, or the variable that says it; null for the providers with an address of their own. */
function serverOf({ provider, address }: SavedModel): string | null {
  if (!hasOwnAddress(provider)) return null;
  return address === undefined ? "OPENSKYDIVE_API_BASE" : address;
}

function title(text: string, server: string | null): HTMLElement {
  return el("div", {}, [el("strong", {}, [text]), ...(server === null ? [] : [el("span", { class: "hint" }, [server])])]);
}

function inUseTitle(now: Settings, text: UiText): HTMLElement {
  if (isDemoModel(now.model)) return title(text.onboarding.demoCard.name, null);
  if (realtimeInUse(now) !== null) return title(tasksInUse(now), null);
  const mine = modelInUse(now);
  return title(nameOf(mine, text), serverOf(mine));
}

export function savedModels({ follow, save, switched }: SavedModelsDeps): HTMLElement {
  const node = el("div", { class: "saved-models", "data-part": "saved-models" });
  async function use({ provider, model, address }: SavedModel, control: HTMLElement): Promise<void> {
    const server = hasOwnAddress(provider) ? { customAddress: address === undefined ? null : address } : {};
    // In Private mode the live model waits, and comes back afterwards.
    const change: Change = (now) => ({ model: { provider, model }, ...server, ...(now.privateMode ? {} : { taskModel: "configured" }) });
    if (await save(change, control)) await switched();
  }
  async function remove(model: SavedModel, control: HTMLElement): Promise<void> {
    await save((now) => ({ savedModels: now.savedModels.filter((each) => !sameModel(each, model)) }), control);
  }
  const action = (label: string, model: SavedModel, text: UiText, run: (model: SavedModel, control: HTMLElement) => Promise<void>): HTMLButtonElement => {
    const server = serverOf(model);
    const name = server === null ? nameOf(model, text) : `${nameOf(model, text)} (${server})`;
    const button = el("button", { type: "button", class: "btn", "aria-label": `${label} ${name}` }, [label]);
    button.addEventListener("click", () => void run(model, button));
    return button;
  };
  follow((now: Settings) => {
    const text = textIn(resolveUiLocale(now.uiLanguage));
    const copy = text.onboarding;
    const mine = modelInUse(now);
    // With a live model on, the configured one waits: it is offered like the others.
    const waiting = realtimeInUse(now) === null ? [] : [mine];
    const others = [...waiting, ...now.savedModels.filter((each) => !sameModel(each, mine))];
    node.replaceChildren(
      el("h3", {}, [copy.modelInUse]),
      el("div", { class: "saved-model on" }, [inUseTitle(now, text)]),
      ...(others.length === 0 ? [] : [el("h3", {}, [copy.otherModels])]),
      ...others.map((model) =>
        el("div", { class: "saved-model" }, [
          title(nameOf(model, text), serverOf(model)),
          action(copy.useModel, model, text, use),
          ...(sameModel(model, mine) ? [] : [action(copy.removeModel, model, text, remove)]),
        ]),
      ),
    );
  });
  return node;
}
