// The providers as a list that says which key was found and where: setup on Windows and Linux shows it.
import type { UiLocale } from "../core/uiLocale";
import { PROVIDER_LIST, type ProviderInfo } from "../core/providers";
import type { KeyStatus } from "../settings/api";
import type { ProviderChooser } from "../settings/modelPicker";
import { el, setText } from "../ui/dom";

export interface ProviderListApi {
  keyStatus(provider: string): Promise<KeyStatus>;
  /** Looks again for keys in the person's environment variables. */
  recheckKeys(): Promise<void>;
}

/** Shown at once; the others are folded until one is in use or has its key. */
const FIRST = ["openrouter", "anthropic", "openai", "ollama"];

function found(provider: ProviderInfo, status: KeyStatus | null, zh: boolean): string {
  if (status === null) return zh ? "未检查" : "Not checked";
  if (status.source === "environment") return zh ? `来自 ${status.variable}` : `From ${status.variable}`;
  if (status.source === "keychain") return zh ? "已保存密钥" : "Saved key";
  if (provider.address === null) return status.addressFound ? zh ? "已找到地址" : "Address found" : zh ? "自定义服务器" : "Your own server";
  return provider.keyVariable === null ? zh ? "无需密钥" : "No key needed" : zh ? "未配置密钥" : "No key";
}

interface Row {
  provider: ProviderInfo;
  input: HTMLInputElement;
  state: HTMLElement;
  node: HTMLElement;
}

function rowFor(provider: ProviderInfo): Row {
  const input = el("input", { type: "radio", name: "provider", value: provider.id });
  const state = el("span", { class: "hint", role: "status" }, ["Checking…"]);
  return { provider, input, state, node: el("label", { class: "provider-row" }, [input, el("span", {}, [provider.name]), state]) };
}

export class ProviderList implements ProviderChooser {
  private readonly rows = PROVIDER_LIST.map(rowFor);
  private readonly others: HTMLDetailsElement;
  private readonly again = el("button", { type: "button", class: "btn" }, ["Check again"]);
  readonly node: HTMLElement;
  private rechecked: () => void = () => {};

  constructor(private readonly api: ProviderListApi, private readonly locale: UiLocale = "en") {
    if (locale === "zh-CN") {
      this.again.textContent = "重新检查";
      for (const { state } of this.rows) state.textContent = "检查中…";
    }
    const nodes = (first: boolean): HTMLElement[] =>
      this.rows.filter(({ provider }) => FIRST.includes(provider.id) === first).map(({ node }) => node);
    const names = this.rows.filter(({ provider }) => !FIRST.includes(provider.id)).map(({ provider }) => provider.name);
    this.others = el("details", {}, [el("summary", { class: "hint" }, [names.join(", ")]), ...nodes(false)]);
    this.node = el("div", { class: "provider-list", role: "radiogroup", "aria-label": locale === "zh-CN" ? "服务商" : "Provider" }, [...nodes(true), this.others, this.again]);
    this.again.addEventListener("click", () => void this.recheck());
    void this.check();
  }

  set(id: string): void {
    for (const { provider, input } of this.rows) {
      input.checked = provider.id === id;
      if (input.checked) this.unfoldFor(provider);
    }
  }

  onPick(picked: (id: string) => void): void {
    for (const { provider, input } of this.rows) input.addEventListener("change", () => input.checked && picked(provider.id));
  }

  onRecheck(rechecked: () => void): void {
    this.rechecked = rechecked;
  }

  private unfoldFor({ id }: ProviderInfo): void {
    if (!FIRST.includes(id)) this.others.open = true;
  }

  private async check(): Promise<void> {
    await Promise.all(
      this.rows.map(async ({ provider, state }) => {
        const status = await this.api.keyStatus(provider.id).catch(() => null);
        setText(state, found(provider, status, this.locale === "zh-CN"));
        const has = status !== null && status.source !== null;
        state.classList.toggle("ok", has);
        if (has) this.unfoldFor(provider);
      }),
    );
  }

  private async recheck(): Promise<void> {
    this.again.disabled = true;
    setText(this.again, this.locale === "zh-CN" ? "检查中…" : "Checking…");
    // When the look fails, the list still shows what was known.
    await this.api.recheckKeys().catch(() => {});
    await this.check();
    setText(this.again, this.locale === "zh-CN" ? "重新检查" : "Check again");
    this.again.disabled = false;
    this.rechecked();
  }
}
