import type { OverlayMode } from "../core/protocol";
import type { KeyLabels } from "../core/shortcuts";
import type { UiText } from "../i18n";

/** What a mode is called and does; its main button says `run`, and `more` is said on its own button alone. */
export type ModeText = { label: string; hint: string; run: string; more?: string };

export const modeText = (mode: OverlayMode, text: UiText): ModeText => text.bar.modes[mode];

/** In this order; their keys, Cmd/Ctrl+1 to 4, follow it. */
export const MODES: readonly { mode: OverlayMode; key: keyof KeyLabels }[] = [
  { mode: "act", key: "modeAct" },
  { mode: "background", key: "modeBackground" },
  { mode: "dry", key: "modeDry" },
  { mode: "guide", key: "modeGuide" },
];
