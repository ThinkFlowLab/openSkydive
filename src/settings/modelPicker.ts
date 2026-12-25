// The provider, model and key fields that the welcome window and Settings both show.
import type { ModelRef } from "../core/modelRef";
import { PROVIDER_LIST, type ProviderInfo } from "../core/providers";
import { onboardingCopy, type OnboardingCopy, type UiLocale } from "../core/uiLocale";
import { el } from "../ui/dom";
import type { KeyStatus, Settings } from "./api";

/** The fields of Settings that the picker shows. */
export type ModelChoice = Pick<Settings, "model" | "customAddress">;
/** What it saves: the address only when a custom server is chosen, so another window's address is never put back. */
export type ModelChange = Pick<Settings, "model"> & Partial<ModelChoice>;

export interface ModelPickerApi {
  keyStatus(provider: string): Promise<KeyStatus>;
  /** Keeps the key in the system keychain. It is never written to a file. */
  storeKey(variable: string, key: string): Promise<void>;
  /** Rejects with a message a person can read. */
  saveModel(change: ModelChange): Promise<void>;
  /** Opens a listed provider's API key page in the default browser. */
  openKeyPage?(provider: string): Promise<void>;
}

/** What the provider is picked with, where it is not the plain list. It also says where each key was found. */
export interface ProviderChooser {
  node: HTMLElement;
  set(id: string): void;
  onPick(picked: (id: string) => void): void;
  /** Called after the keys were looked for again. */
  onRecheck(rechecked: () => void): void;
}

export interface ModelPickerOptions {
  chooser?: ProviderChooser;
  inUse: ModelChoice;
  saveLabel: string;
  /** Optional second submit button (e.g. "Save and test") that saves and calls its own callback without leaving the page. */
  secondarySave?: { label: string; saved: (choice: ModelChoice) => void };
  /** Buttons shown beside Save. */
  actions: HTMLElement[];
  saved: (choice: ModelChoice) => void;
  /** Told each reason the form shows for a refused save, which nobody sees once the form is gone. */
  refused?: (reason: string) => void;
  /** UI language for labels, notes and validation errors; defaults to English. */
  locale?: UiLocale;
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

function keySourceParts(provider: ProviderInfo, copy: OnboardingCopy, openKeyPage?: () => void): (string | HTMLElement)[] {
  if (provider.keyPage === null) return [];
  if (openKeyPage === undefined) return [`${copy.keyGetPrefix}${provider.keyPage}. `];
  const link = el("button", { type: "button", class: "inline-link", "data-part": "key-page-link" }, [provider.keyPage]);
  link.addEventListener("click", (event) => {
    event.preventDefault();
    openKeyPage();
  });
  return [copy.keyGetPrefix, link, ". "];
}

function keyNoteParts(provider: ProviderInfo, status: KeyStatus, copy: OnboardingCopy, openKeyPage?: () => void): (string | HTMLElement)[] {
  if (status.found) return [copy.keySetNote(status.variable ?? "")];
  return [
    ...keySourceParts(provider, copy, openKeyPage),
    copy.keyStoreKeychain(status.variable ?? ""),
  ];
}

/** The key note beside a chooser, which can look for the keys again. */
function sourceNoteParts(provider: ProviderInfo, status: KeyStatus, copy: OnboardingCopy, openKeyPage?: () => void): (string | HTMLElement)[] {
  if (status.source === "environment") return [copy.keyEnvNote(status.variable ?? "")];
  if (status.source === "keychain") return [copy.keyKeychainNote];
  return [...keySourceParts(provider, copy, openKeyPage), copy.keyStoreKeychainShort];
}

/** Whether a task can start with this choice: it has its key, or its address when it is a server of the person's own. */
export function isReady(choice: ModelChoice, status: KeyStatus): boolean {
  if (providerFor(choice.model.provider).address !== null) return status.found;
  return choice.customAddress !== null || status.addressFound;
}

/** A base address without a key in it: the settings file keeps it as plain text. */
function isServerAddress(text: string): boolean {
  if (!/^https?:\/\/[^?#]+$/i.test(text) || !URL.canParse(text)) return false;
  const url = new URL(text);
  return url.username + url.password === "";
}

/** The listed provider with this id, or the first one, as for Demo, which is not listed. */
function providerFor(id: string): ProviderInfo {
  const found = PROVIDER_LIST.find((listed) => listed.id === id);
  return found === undefined ? (PROVIDER_LIST[0] as ProviderInfo) : found;
}

/** The suggested model or another one, as a choice over the box that has the ID to save. */
class ModelField {
  private readonly suggested = el("input", { type: "radio", name: "model-choice", value: "suggested" });
  private readonly another = el("input", { type: "radio", name: "model-choice", value: "another" });
  private readonly name = el("code");
  private readonly choice: HTMLElement;
  private readonly typedRow: HTMLLabelElement;
  private typed = "";
  private suggestion = "";
  readonly input = el("input", { type: "text", spellcheck: "false", autocomplete: "off" });
  readonly nodes: HTMLElement[];

  constructor(copy: OnboardingCopy) {
    this.choice = el("div", { class: "field-row", "data-part": "model-choice", role: "radiogroup", "aria-label": copy.modelChoiceLabel }, [
      el("span", { class: "label" }, [copy.modelChoiceLabel]),
      el("div", { class: "model-choice" }, [
        el("label", {}, [this.suggested, this.name, el("span", { class: "recommended-badge" }, [copy.suggestedBadge])]),
        el("label", {}, [this.another, copy.anotherModel]),
      ]),
    ]);
    this.input.placeholder = copy.modelIdPlaceholder;
    this.typedRow = row(copy.modelLabel, this.input, el("span", { class: "hint" }, [copy.modelIdHint]));
    this.nodes = [this.choice, this.typedRow];
    this.suggested.addEventListener("change", () => {
      this.typed = this.input.value;
      this.input.value = this.suggestion;
      this.fold(true);
    });
    this.another.addEventListener("change", () => {
      this.input.value = this.typed;
      this.fold(false);
      this.input.focus();
    });
    // Text put back into the box by code (drafts.ts) says so with "change".
    this.input.addEventListener("change", () => this.follow());
  }

  show(suggestion: string, value: string): void {
    this.suggestion = suggestion;
    this.typed = "";
    this.name.textContent = suggestion;
    this.choice.hidden = suggestion === "";
    this.input.value = value;
    this.follow();
  }

  private follow(): void {
    const suggested = this.suggestion !== "" && this.input.value === this.suggestion;
    this.suggested.checked = suggested;
    this.another.checked = !suggested;
    this.fold(suggested);
  }

  /** A class, since drafts.ts reads a `hidden` box as one without unsaved text. */
  private fold(on: boolean): void {
    this.typedRow.classList.toggle("folded", on);
  }
}

class ModelPicker {
  private readonly copy: OnboardingCopy;
  private readonly select = el("select", {}, PROVIDER_LIST.map((listed) => el("option", { value: listed.id }, [listed.name])));
  private readonly address = el("input", { type: "text", spellcheck: "false", autocomplete: "off" });
  private readonly addressRow: HTMLLabelElement;
  private readonly model: ModelField;
  private readonly key = el("input", { type: "password", spellcheck: "false", autocomplete: "off" });
  private readonly note = el("span", { class: "hint" });
  private readonly keyRow: HTMLLabelElement;
  private readonly about = el("p", { class: "hint" });
  private readonly error = el("p", { class: "alert", role: "alert" });
  private readonly saveButton: HTMLButtonElement;
  private readonly secondaryButton: HTMLButtonElement | null;
  private readonly fields: HTMLFieldSetElement;
  readonly form: HTMLFormElement;
  private inUse: ModelChoice;
  private provider: ProviderInfo;
  /** The picked provider's key status, or null when it could not be checked. */
  private checking: Promise<KeyStatus | null> = Promise.resolve(null);

  constructor(private readonly api: ModelPickerApi, private readonly options: ModelPickerOptions) {
    this.copy = onboardingCopy(options.locale ?? "en");
    this.addressRow = row(this.copy.addressLabel, this.address, null);
    this.model = new ModelField(this.copy);
    this.keyRow = row(this.copy.apiKeyLabel, this.key, this.note);
    this.saveButton = el("button", { type: "submit", class: "btn primary" }, [options.saveLabel]);
    this.secondaryButton = options.secondarySave === undefined
      ? null
      : el("button", { type: "button", class: "btn", "data-part": "save-verify" }, [options.secondarySave.label]);
    this.fields = el("fieldset", {}, [
      options.chooser === undefined ? row(this.copy.providerLabel, this.select, null) : options.chooser.node,
      this.addressRow,
      ...this.model.nodes,
      this.keyRow,
      this.about,
      this.error,
      el("div", { class: "actions" }, [
        this.saveButton,
        ...(this.secondaryButton === null ? [] : [this.secondaryButton]),
        ...options.actions,
      ]),
    ]);
    this.form = el("form", { class: "model-picker" }, [this.fields]);
    this.inUse = options.inUse;
    this.provider = providerFor(options.inUse.model.provider);
    if (options.inUse.customAddress !== null) this.address.value = options.inUse.customAddress;
    this.show();
    this.settle();
    const pick = (id: string): void => {
      this.provider = providerFor(id);
      this.show();
    };
    this.select.addEventListener("change", () => pick(this.select.value));
    options.chooser?.onPick(pick);
    options.chooser?.onRecheck(() => this.check());
    this.secondaryButton?.addEventListener("click", () => {
      if (!this.fields.disabled && options.secondarySave !== undefined) {
        void this.submit(options.secondarySave.saved, this.secondaryButton!);
      }
    });
    this.form.addEventListener("submit", (event) => {
      event.preventDefault();
      if (!this.fields.disabled) void this.submit(options.saved, this.saveButton);
    });
  }

  private show(): void {
    const picked = this.provider;
    this.select.value = picked.id;
    this.options.chooser?.set(picked.id);
    this.model.show(picked.suggestedModel, this.inUse.model.provider === picked.id ? this.inUse.model.model : picked.suggestedModel);
    this.key.value = "";
    this.addressRow.hidden = picked.address !== null;
    this.keyRow.hidden = picked.keyVariable === null;
    this.about.textContent = picked.about;
    this.error.textContent = "";
    this.check();
  }

  /** Takes what the boxes show as stored: text typed after it differs from `defaultValue`. A key is never put there. */
  private settle(): void {
    for (const box of [this.address, this.model.input]) box.defaultValue = box.value;
  }

  /** Checks the picked provider's key. A late answer for a provider picked earlier is not shown. */
  private check(): void {
    const asked = this.provider;
    this.note.textContent = "";
    this.key.disabled = false;
    this.key.placeholder = asked.keyOptional ? this.copy.keyOptionalPlaceholder : this.copy.keyPastePlaceholder(asked.name);
    this.checking = this.api.keyStatus(asked.id).catch(() => null);
    void this.checking.then((status) => {
      if (this.provider === asked) this.showKey(status);
    });
  }

  private showKey(status: KeyStatus | null): void {
    this.address.placeholder = status?.addressFound === true ? "OPENSKYDIVE_API_BASE is set" : "https://your-server/v1";
    this.note.classList.toggle("ok", status !== null && status.found);
    if (status === null) {
      this.note.textContent = this.copy.keyCheckError;
    } else {
      const openKeyPage = this.api.openKeyPage;
      const open = openKeyPage === undefined
        ? undefined
        : () => {
            this.error.textContent = "";
            void openKeyPage(this.provider.id).catch((failure: unknown) => {
              this.error.textContent = failure instanceof Error ? failure.message : String(failure);
            });
          };
      const parts = this.options.chooser === undefined
        ? keyNoteParts(this.provider, status, this.copy, open)
        : sourceNoteParts(this.provider, status, this.copy, open);
      this.note.replaceChildren(...parts);
    }
    if (this.options.chooser === undefined || status?.source !== "environment") return;
    // A key pasted here would be saved and never used.
    this.key.value = "";
    this.key.disabled = true;
    this.key.placeholder = this.copy.keyUsingEnv(status.variable ?? "");
  }

  private async submit(onSaved: (choice: ModelChoice) => void, trigger: HTMLButtonElement): Promise<void> {
    this.fields.disabled = true;
    this.error.textContent = "";
    try {
      this.inUse = await this.save();
    } catch (failure) {
      this.fields.disabled = false;
      this.error.textContent = failure instanceof Error ? failure.message : String(failure);
      (failure instanceof Refused ? failure.field : trigger).focus();
      this.options.refused?.(this.error.textContent);
      return;
    }
    this.fields.disabled = false;
    this.settle();
    trigger.focus();
    onSaved(this.inUse);
  }

  /** The key goes first: when it cannot be stored, the model in use stays. */
  private async save(): Promise<ModelChoice> {
    const status = await this.checkedStatus();
    const address = this.provider.address === null ? { customAddress: this.enteredAddress(status) } : {};
    const model = { provider: this.provider.id, model: this.model.input.value.trim() };
    if (model.model === "") throw new Refused(this.copy.enterModelId, this.model.input);
    await this.saveKey(status);
    await this.api.saveModel({ model, ...address });
    return { ...this.inUse, model, ...address };
  }

  private async checkedStatus(): Promise<KeyStatus> {
    const status = await this.checking;
    if (status !== null) return status;
    this.check();
    throw new Refused(this.copy.keyCheckRetry, this.saveButton);
  }

  private enteredAddress(status: KeyStatus): string | null {
    const entered = this.address.value.trim();
    if (entered === "" && status.addressFound) return null;
    if (entered === "") throw new Refused(this.copy.enterServerAddress, this.address);
    if (isServerAddress(entered)) return entered;
    throw new Refused(this.copy.invalidServerAddress, this.address);
  }

  private async saveKey(status: KeyStatus): Promise<void> {
    const pasted = this.key.value.trim();
    if (pasted === "") {
      if (status.found || this.provider.keyOptional) return;
      throw new Refused(this.copy.pasteProviderKey(this.provider.name), this.key);
    }
    if (status.variable !== null) await this.storeKey(status.variable, pasted);
  }

  private async storeKey(variable: string, pasted: string): Promise<void> {
    try {
      await this.api.storeKey(variable, pasted);
    } catch {
      throw new Refused(this.copy.keySaveFailed(variable), this.key);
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
