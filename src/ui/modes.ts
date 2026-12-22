import type { OverlayMode } from "../core/protocol";
import type { KeyLabels } from "../core/shortcuts";

export interface ModeInfo {
  mode: OverlayMode;
  label: string;
  /** One line under the mode buttons. */
  hint: string;
  /** What the hint has no room for, shown on hover. */
  more?: string;
  /** What the main button says. */
  run: string;
  key: keyof KeyLabels;
}

const INFO: Record<OverlayMode, Omit<ModeInfo, "mode">> = {
  act: { label: "Act", hint: "It clicks and types for you, with the app in front.", run: "Run", key: "modeAct" },
  background: { label: "Background", hint: "It clicks and types for you, without bringing the app to the front.", more: "Your mouse and keyboard pause it only during a step that takes them over.", run: "Run", key: "modeBackground" },
  dry: { label: "Dry run", hint: "It plans every step and shows them, but touches nothing.", run: "Plan", key: "modeDry" },
  guide: { label: "Guide", hint: "It points at where to click, and you do the clicking.", run: "Guide me", key: "modeGuide" },
};

export const modeInfo = (mode: OverlayMode): ModeInfo => ({ mode, ...INFO[mode] });

/** In this order; their keys, Cmd/Ctrl+1 to 4, follow it. */
export const MODES: readonly ModeInfo[] = (["act", "background", "dry", "guide"] as const).map(modeInfo);
