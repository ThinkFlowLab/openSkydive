// The provider, model and key fields that the welcome window and Settings both show.
import type { ModelRef } from "../core/modelRef";
import { PROVIDER_LIST, type ProviderInfo } from "../core/providers";
import { el } from "../ui/dom";
import type { KeyStatus } from "./api";

export interface ModelPickerApi {
  keyStatus(provider: string): Promise<KeyStatus>;
  /** Keeps the key in the system keychain. It is never written to a file. */
  storeKey(variable: string, key: string): Promise<void>;
  /** Rejects with a message a person can read. */
  saveModel(model: ModelRef): Promise<void>;
}

export interface ModelPickerOptions {
  /** The model in use now. */
  model: ModelRef;
  saveLabel: string;
  /** Buttons shown beside Save. */
  actions: HTMLElement[];
  saved: (model: ModelRef) => void;
}

/** Why a save stopped, and the field to fix it in. */
class Refused extends Error {
  constructor(message: string, readonly field: HTMLElement) {
    super(message);
  }
}

function row(label: string, control: HTMLElement, note: HTMLElement | null): HTMLLabelElement {
  return el("label", { class: "field-row" }, [el("span", { class: "label" }, [label]), control, ...(note === null ? [] : [note])]);
}

function keyNote(provider: ProviderInfo, status: KeyStatus): string {
  if (status.found) return `${status.variable} is set. To replace it, paste a new key. A variable set in your shell wins.`;
  const source = provider.keyPage === null ? "" : `Get one at ${provider.keyPage}. `;
  return `${source}Stored in the system keychain as ${status.variable}. A variable set in your shell wins.`;
}

/** The listed provider with this id, or the first one, as for Demo, which is not listed. */
function providerFor(id: string): ProviderInfo {
  const found = PROVIDER_LIST.find((listed) => listed.id === id);
  return found === undefined ? (PROVIDER_LIST[0] as ProviderInfo) : found;
}

class ModelPicker {
  private readonly select = el("select", {}, PROVIDER_LIST.map((listed) => el("option", { value: listed.id }, [listed.name])));
  private readonly model = el("input", { type: "text", spellcheck: "false", autocomplete: "off" });
  private readonly key = el("input", { type: "password", spellcheck: "false", autocomplete: "off" });
  private readonly note = el("span", { class: "hint" });
  private readonly keyRow = row("API key", this.key, this.note);
  private readonly about = el("p", { class: "hint" });
  private readonly error = el("p", { class: "alert", role: "alert" });
  private readonly saveButton: HTMLButtonElement;
  private readonly fields: HTMLFieldSetElement;
  readonly form: HTMLFormElement;
  private inUse: ModelRef;
  private provider: ProviderInfo;
  /** The picked provider's key status, or null when it could not be checked. */
  private checking: Promise<KeyStatus | null> = Promise.resolve(null);

  constructor(private readonly api: ModelPickerApi, private readonly options: ModelPickerOptions) {
    this.saveButton = el("button", { type: "submit", class: "btn primary" }, [options.saveLabel]);
    this.fields = el("fieldset", {}, [
      row("Provider", this.select, null),
      row("Model", this.model, null),
      this.keyRow,
      this.about,
      this.error,
      el("div", { class: "actions" }, [this.saveButton, ...options.actions]),
    ]);
    this.form = el("form", { class: "model-picker" }, [this.fields]);
    this.inUse = options.model;
    this.provider = providerFor(options.model.provider);
    this.show();
    this.select.addEventListener("change", () => {
      this.provider = providerFor(this.select.value);
      this.show();
    });
    this.form.addEventListener("submit", (event) => {
      event.preventDefault();
      if (!this.fields.disabled) void this.submit();
    });
  }

  private show(): void {
    const picked = this.provider;
    this.select.value = picked.id;
    this.model.value = this.inUse.provider === picked.id ? this.inUse.model : picked.suggestedModel;
    this.model.placeholder = picked.exampleModel;
    this.key.value = "";
    this.key.placeholder = picked.keyOptional ? "Only if your server needs one" : `Paste your ${picked.name} key`;
    this.keyRow.hidden = picked.keyVariable === null;
    this.about.textContent = picked.about;
    this.error.textContent = "";
    this.check();
  }

  /** Checks the picked provider's key. A late answer for a provider picked earlier is not shown. */
  private check(): void {
    const asked = this.provider;
    this.note.textContent = "";
    this.checking = this.api.keyStatus(asked.id).catch(() => null);
    void this.checking.then((status) => {
      if (this.provider === asked) this.showKey(status);
    });
  }

  private showKey(status: KeyStatus | null): void {
    this.note.classList.toggle("ok", status !== null && status.found);
    this.note.textContent = status === null ? "Could not check the API key." : keyNote(this.provider, status);
  }

  private async submit(): Promise<void> {
    this.fields.disabled = true;
    this.error.textContent = "";
    try {
      this.inUse = await this.save();
    } catch (failure) {
      this.fields.disabled = false;
      this.error.textContent = failure instanceof Error ? failure.message : String(failure);
      (failure instanceof Refused ? failure.field : this.saveButton).focus();
      return;
    }
    this.fields.disabled = false;
    this.saveButton.focus();
    this.options.saved(this.inUse);
  }

  /** The key goes first: when it cannot be stored, the model in use stays. */
  private async save(): Promise<ModelRef> {
    const chosen: ModelRef = { provider: this.provider.id, model: this.model.value.trim() };
    if (chosen.model === "") throw new Refused("Enter a model ID.", this.model);
    await this.saveKey();
    await this.api.saveModel(chosen);
    return chosen;
  }

  private async saveKey(): Promise<void> {
    const status = await this.checking;
    if (status === null) {
      this.check();
      throw new Refused("Could not check the API key. Try again.", this.saveButton);
    }
    const pasted = this.key.value.trim();
    if (pasted === "") {
      if (status.found || this.provider.keyOptional) return;
      throw new Refused(`Paste your ${this.provider.name} key.`, this.key);
    }
    if (status.variable !== null) await this.storeKey(status.variable, pasted);
  }

  private async storeKey(variable: string, pasted: string): Promise<void> {
    try {
      await this.api.storeKey(variable, pasted);
    } catch {
      throw new Refused(`Could not confirm that ${variable} was saved. Check your system keychain and try again.`, this.key);
    }
    this.key.value = "";
    this.check();
  }
}

/** Locks the form while one of its other buttons saves, so two saves never overlap. */
export async function whileLocked<T>(action: HTMLButtonElement, save: () => Promise<T>): Promise<T> {
  const fields = action.closest("fieldset") as HTMLFieldSetElement;
  fields.disabled = true;
  try {
    return await save();
  } finally {
    fields.disabled = false;
  }
}

export function createModelPicker(api: ModelPickerApi, options: ModelPickerOptions): HTMLFormElement {
  return new ModelPicker(api, options).form;
}
