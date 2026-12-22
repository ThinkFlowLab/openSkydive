import { PROVIDER_LIST } from "./providers";

const DEMO = "demo";

export const PROVIDERS: readonly string[] = [...PROVIDER_LIST.map((provider) => provider.id), DEMO];

export interface ModelRef {
  provider: string;
  model: string;
}

/** The scripted Demo: no model runs, nothing is sent over the network, and nothing is clicked. */
export const DEMO_MODEL: ModelRef = { provider: DEMO, model: "scripted" };

export const isDemoModel = (ref: ModelRef): boolean => ref.provider === DEMO;

export type Result<T> = { ok: true; value: T } | { ok: false; error: string };

/** Reads the short form `provider/model`. The model id may itself contain slashes. */
export function parseModelRef(text: string): Result<ModelRef> {
  const trimmed = text.trim();
  const slash = trimmed.indexOf("/");
  const provider = trimmed.slice(0, Math.max(slash, 0));
  const model = trimmed.slice(slash + 1);
  if (slash <= 0 || model === "") return { ok: false, error: "Use the form provider/model" };
  if (!PROVIDERS.includes(provider)) return { ok: false, error: `Unknown provider "${provider}"` };
  return { ok: true, value: { provider, model } };
}

export function formatModelRef(ref: ModelRef): string {
  return `${ref.provider}/${ref.model}`;
}
