// The providers of one route as buttons that say whose key was found, and who gets the screen content.
import { fill, textIn, type UiLocale } from "../i18n";
import { PROVIDER_LIST, signsIn, type ProviderInfo } from "../core/providers";
import type { KeyStatus } from "../settings/api";
import type { ProviderChooser } from "../settings/modelPicker";
import { PLANS_NOT_YET, plansNote } from "../settings/plansNotYet";
import { el, setShown, setText } from "../ui/dom";

export interface ProviderListApi {
  keyStatus(provider: string, server?: string): Promise<KeyStatus>;
  openRepository(): Promise<void>;
  /** Looks again for keys in the person's environment variables. */
  recheckKeys(): Promise<void>;
}

/** What runs the tasks: a provider's service, or a server the person runs. */
export type ModelRoute = "cloud" | "own";

/** A server by address belongs to both: a gateway takes a key, and a server at home may take none. */
const onRoute = (provider: ProviderInfo, route: ModelRoute): boolean =>
  provider.address === null || (provider.keyVariable !== null || signsIn(provider)) === (route === "cloud");

/** Who gets what a task sends, or null for the server at the address. */
const recipient = (provider: ProviderInfo): string | null =>
  signsIn(provider) ? "OpenAI" : provider.address === null || provider.keyVariable === null ? null : provider.name;

export const providersFor = (route: ModelRoute): ProviderInfo[] => PROVIDER_LIST.filter((listed) => onRoute(listed, route));

interface Row {
  provider: ProviderInfo;
  input: HTMLInputElement;
  state: HTMLElement;
  node: HTMLElement;
}

export class ProviderList implements ProviderChooser {
  private readonly copy;
  private readonly rows: Row[];
  private readonly goes = el("p", { class: "hint", "data-part": "goes-to" });
  private readonly again: HTMLButtonElement;
  private readonly lookAgain: HTMLElement;
  readonly node: HTMLElement;
  private rechecked: () => void = () => {};

  /** `lookForAll`: on a Mac each saved key that is read can bring up a keychain prompt, so only the picked one is read there. */
  constructor(private readonly api: ProviderListApi, private readonly route: ModelRoute, locale: UiLocale, private readonly lookForAll: boolean) {
    this.copy = textIn(locale).onboarding;
    this.rows = providersFor(route).map((provider) => this.rowFor(provider));
    this.again = el("button", { type: "button", class: "inline-link" }, [this.copy.checkAgain]);
    this.lookAgain = el("p", { class: "hint" }, [this.copy.environmentKeys, " ", this.again]);
    this.node = el("div", { class: "provider-list" }, [
      el("div", { class: "provider-chips", role: "radiogroup", "aria-label": this.copy.providerLabel }, [
        ...this.rows.map(({ node }) => node),
        ...(route === "cloud" ? PLANS_NOT_YET.map((name) => this.notYet(name)) : []),
      ]),
      ...(route === "cloud" ? [plansNote(api.openRepository, locale, this.copy.plansNews)] : []),
      this.lookAgain,
      this.goes,
    ]);
    this.again.addEventListener("click", () => void this.recheck());
    void this.check();
  }

  set(id: string): void {
    for (const { provider, input } of this.rows) {
      input.checked = provider.id === id;
      if (!input.checked) continue;
      setShown(this.lookAgain, provider.keyVariable !== null);
      const name = recipient(provider);
      setText(this.goes, name === null ? this.copy.goesToAddress : fill(this.copy.goesTo, { name }));
    }
  }

  onPick(picked: (id: string) => void): void {
    for (const { provider, input } of this.rows) input.addEventListener("change", () => input.checked && picked(provider.id));
  }

  onRecheck(rechecked: () => void): void {
    this.rechecked = rechecked;
  }

  private rowFor(provider: ProviderInfo): Row {
    const input = el("input", { type: "radio", name: "provider", value: provider.id });
    const state = el("span", { class: "hint ok", role: "status" });
    const name = provider.address !== null ? provider.name : this.route === "cloud" ? this.copy.otherProvider : this.copy.otherServer;
    return { provider, input, state, node: el("label", { class: "provider-chip" }, [input, el("span", {}, [name]), state]) };
  }

  private notYet(name: string): HTMLElement {
    const input = el("input", { type: "radio", name: "provider", value: name, disabled: "" });
    return el("label", { class: "provider-chip not-yet" }, [input, el("span", {}, [name]), el("span", { class: "hint" }, [this.copy.planNotYet])]);
  }

  private async check(): Promise<void> {
    if (!this.lookForAll) return;
    await Promise.all(
      this.rows.map(async ({ provider, state }) => {
        const status = await this.api.keyStatus(provider.id).catch(() => null);
        setText(state, status !== null && status.source !== null ? this.copy.keyFound : "");
      }),
    );
  }

  private async recheck(): Promise<void> {
    this.again.disabled = true;
    setText(this.again, this.copy.checking);
    // When the look fails, the list still shows what was known.
    await this.api.recheckKeys().catch(() => {});
    await this.check();
    setText(this.again, this.copy.checkAgain);
    this.again.disabled = false;
    this.rechecked();
  }
}
