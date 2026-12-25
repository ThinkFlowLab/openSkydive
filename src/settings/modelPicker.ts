// The provider, model and key fields that the welcome window and Settings both show.
import type { ModelRef } from "../core/modelRef";
import { aboutProvider, PROVIDER_LIST, providerName, type ProviderInfo } from "../core/providers";
import { fill, textIn, type OnboardingText, type UiLocale, type UiText } from "../i18n";
import { el } from "../ui/dom";
import type { KeyStatus, Settings } from "./api";

/** The fields of Settings that the picker shows. */
export type ModelChoice = Pick<Settings, "model" | "customAddress" | "serverAddresses">;
/** What it saves: an address only for the server that is chosen, so another window's address is never put back. */
export type ModelChange = Pick<Settings, "model"> & Partial<Pick<Settings, "customAddress">> & {
  /** Where the chosen server that needs no key runs; null for its listed address. */
  server?: { provider: string; address: string | null };
};

/** The change on top of the settings stored when it is saved. */
export function changed(now: ModelChoice, { server, ...change }: ModelChange): ModelChoice {
  if (server === undefined) return { ...now, ...change };
  const { [server.provider]: _before, ...others } = now.serverAddresses;
  const serverAddresses = server.address === null ? others : { ...others, [server.provider]: server.address };
  return { ...now, ...change, serverAddresses };
}

export interface ModelPickerApi {
  /** `server` is a custom server's address: the keychain has a key for each. */
  keyStatus(provider: string, server?: string): Promise<KeyStatus>;
  /** Keeps the key in the system keychain. It is never written to a file. */
  storeKey(variable: string, key: string, server?: string): Promise<void>;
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
  /** The provider picked first; the one in use when left out. */
  startAt?: string;
  saveLabel: string;
  /** Shown between the fields and the buttons: what came of the last save. */
  result?: HTMLElement;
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

function keySourceParts(provider: ProviderInfo, copy: OnboardingText, openKeyPage?: () => void): (string | HTMLElement)[] {
  if (provider.keyPage === null) return [];
  if (openKeyPage === undefined) return [copy.keyGetPrefix + fill(copy.keyFrom, { page: provider.keyPage })];
  const link = el("button", { type: "button", class: "inline-link", "data-part": "key-page-link" }, [provider.keyPage]);
  link.addEventListener("click", (event) => {
    event.preventDefault();
    openKeyPage();
  });
  return [copy.keyGetPrefix, link, fill(copy.keyFrom, { page: "" })];
}

function keyNoteParts(provider: ProviderInfo, status: KeyStatus, copy: OnboardingText, openKeyPage?: () => void): (string | HTMLElement)[] {
  if (provider.address === null) return [status.found ? copy.serverKeySetNote : copy.serverKeyStore];
  if (status.found) return [fill(copy.keySetNote, { variable: status.variable ?? "" })];
  return [
    ...keySourceParts(provider, copy, openKeyPage),
    fill(copy.keyStoreKeychain, { variable: status.variable ?? "" }),
  ];
}

/** The key note beside a chooser, which can look for the keys again. */
function sourceNoteParts(provider: ProviderInfo, status: KeyStatus, copy: OnboardingText, openKeyPage?: () => void): (string | HTMLElement)[] {
  if (status.source === "environment") return [fill(copy.keyEnvNote, { variable: status.variable ?? "" })];
  if (status.source === "keychain") return [copy.keyKeychainNote];
  return [...keySourceParts(provider, copy, openKeyPage), copy.keyStoreKeychainShort];
}

/** Whether a task can start with this choice: it has its key, or its address when it is a server of the person's own. */
export function isReady(choice: Pick<Settings, "model" | "customAddress">, status: KeyStatus): boolean {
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

  constructor(copy: OnboardingText) {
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

/** A server of the person's own: one by address, or one that needs no key. */
const hasAddressField = ({ address, keyVariable }: ProviderInfo): boolean => address === null || keyVariable === null;

class ModelPicker {
  private readonly text: UiText;
  private readonly copy: OnboardingText;
  private readonly select = el("select", {});
  private readonly address = el("input", { type: "text", spellcheck: "false", autocomplete: "off" });
  private readonly addressRow: HTMLLabelElement;
  private readonly model: ModelField;
  private readonly key = el("input", { type: "password", spellcheck: "false", autocomplete: "off" });
  private readonly note = el("span", { class: "hint" });
  private readonly keyRow: HTMLLabelElement;
  private readonly about = el("p", { class: "hint" });
  private readonly error = el("p", { class: "alert", role: "alert" });
  private readonly saveButton: HTMLButtonElement;
  private readonly fields: HTMLFieldSetElement;
  readonly form: HTMLFormElement;
  private inUse: ModelChoice;
  private provider: ProviderInfo;
  /** The picked provider's key status, or null when it could not be checked. */
  private checking: Promise<KeyStatus | null> = Promise.resolve(null);

  constructor(private readonly api: ModelPickerApi, private readonly options: ModelPickerOptions) {
    this.text = textIn(options.locale ?? "en");
    this.copy = this.text.onboarding;
    this.select.replaceChildren(...PROVIDER_LIST.map((listed) => el("option", { value: listed.id }, [providerName(listed, this.text)])));
    this.addressRow = row(this.copy.addressLabel, this.address, null);
    this.model = new ModelField(this.copy);
    this.keyRow = row(this.copy.apiKeyLabel, this.key, this.note);
    this.saveButton = el("button", { type: "submit", class: "btn primary" }, [options.saveLabel]);
    this.fields = el("fieldset", {}, [
      options.chooser === undefined ? row(this.copy.providerLabel, this.select, null) : options.chooser.node,
      this.addressRow,
      ...this.model.nodes,
      this.keyRow,
      this.about,
      this.error,
      ...(options.result === undefined ? [] : [options.result]),
      el("div", { class: "actions" }, [this.saveButton, ...options.actions]),
    ]);
    this.form = el("form", { class: "model-picker" }, [this.fields]);
    this.inUse = options.inUse;
    this.provider = providerFor(options.startAt === undefined ? options.inUse.model.provider : options.startAt);
    this.show();
    this.settle();
    const pick = (id: string): void => {
      this.provider = providerFor(id);
      this.show();
    };
    this.select.addEventListener("change", () => pick(this.select.value));
    this.address.addEventListener("change", () => this.check());
    options.chooser?.onPick(pick);
    options.chooser?.onRecheck(() => this.check());
    this.form.addEventListener("submit", (event) => {
      event.preventDefault();
      if (!this.fields.disabled) void this.submit();
    });
  }

  private show(): void {
    const picked = this.provider;
    this.select.value = picked.id;
    this.options.chooser?.set(picked.id);
    this.model.show(picked.suggestedModel, this.inUse.model.provider === picked.id ? this.inUse.model.model : picked.suggestedModel);
    this.key.value = "";
    this.addressRow.hidden = !hasAddressField(picked);
    this.address.value = this.savedAddress(picked);
    this.keyRow.hidden = picked.keyVariable === null;
    this.about.textContent = aboutProvider(picked, this.text);
    this.error.textContent = "";
    this.check();
  }

  private savedAddress({ id, address }: ProviderInfo): string {
    const saved = address === null ? this.inUse.customAddress : this.inUse.serverAddresses[id];
    if (typeof saved === "string") return saved;
    return address === null ? "" : address;
  }

  private addressPlaceholder(inShell: boolean): string {
    if (this.provider.address !== null) return this.provider.address;
    return inShell ? fill(this.copy.addressSet, { variable: "OPENSKYDIVE_API_BASE" }) : "https://your-server/v1";
  }

  /** Takes what the boxes show as stored: text typed after it differs from `defaultValue`. A key is never put there. */
  private settle(): void {
    for (const box of [this.address, this.model.input]) box.defaultValue = box.value;
  }

  /** Checks the picked provider's key. A late answer for a provider or an address from before is not shown. */
  private check(): void {
    const asked = this.provider;
    this.note.textContent = "";
    this.key.disabled = false;
    this.key.placeholder = asked.keyOptional ? this.copy.keyOptionalPlaceholder : fill(this.copy.keyPastePlaceholder, { providerName: providerName(asked, this.text) });
    const checking = this.api.keyStatus(asked.id, this.server()).catch(() => null);
    this.checking = checking;
    void checking.then((status) => {
      if (this.checking === checking) this.showKey(status);
    });
  }

  /** The custom server that a key is for: what the box says, empty for the shell's address. */
  private server(): string | undefined {
    return this.provider.address === null ? this.address.value.trim() : undefined;
  }

  private showKey(status: KeyStatus | null): void {
    this.address.placeholder = this.addressPlaceholder(status?.addressFound === true);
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
    this.key.placeholder = fill(this.copy.keyUsingEnv, { variable: status.variable ?? "" });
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
      this.options.refused?.(this.error.textContent);
      return;
    }
    this.fields.disabled = false;
    this.settle();
    this.saveButton.focus();
    this.options.saved(this.inUse);
  }

  /** The key goes first: when it cannot be stored, the model in use stays. */
  private async save(): Promise<ModelChoice> {
    const status = await this.checkedStatus();
    const address = this.addressChange(status);
    const model = { provider: this.provider.id, model: this.model.input.value.trim() };
    if (model.model === "") throw new Refused(this.copy.enterModelId, this.model.input);
    await this.saveKey(status);
    const change = { model, ...address };
    await this.api.saveModel(change);
    return changed(this.inUse, change);
  }

  private async checkedStatus(): Promise<KeyStatus> {
    const status = await this.checking;
    if (status !== null) return status;
    this.check();
    throw new Refused(this.copy.keyCheckRetry, this.saveButton);
  }

  private addressChange(status: KeyStatus): Omit<ModelChange, "model"> {
    const { id, address } = this.provider;
    if (address === null) return { customAddress: this.enteredAddress(status.addressFound) };
    if (!hasAddressField(this.provider)) return {};
    // An empty box is the listed address again.
    const entered = this.enteredAddress(true);
    return { server: { provider: id, address: entered === address ? null : entered } };
  }

  private enteredAddress(mayBeEmpty: boolean): string | null {
    const entered = this.address.value.trim();
    if (entered === "" && mayBeEmpty) return null;
    if (entered === "") throw new Refused(this.copy.enterServerAddress, this.address);
    if (isServerAddress(entered)) return entered;
    throw new Refused(this.copy.invalidServerAddress, this.address);
  }

  private async saveKey(status: KeyStatus): Promise<void> {
    const pasted = this.key.value.trim();
    if (pasted === "") {
      if (status.found || this.provider.keyOptional) return;
      throw new Refused(fill(this.copy.pasteProviderKey, { providerName: providerName(this.provider, this.text) }), this.key);
    }
    if (status.variable !== null) await this.storeKey(status.variable, pasted);
  }

  private async storeKey(variable: string, pasted: string): Promise<void> {
    try {
      await this.api.storeKey(variable, pasted, this.server());
    } catch {
      throw new Refused(fill(this.copy.keySaveFailed, { variable }), this.key);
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
