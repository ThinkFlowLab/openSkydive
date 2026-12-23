import type { OverlayState, Preferences } from "../core/overlayState";

/** That the person turned the mic off in the panel, kept while the app runs: a page loaded again leaves it off. */
const KEY = "openskydive.micOff";

export const loadMicOff = (storage: Pick<Storage, "getItem">): Preferences =>
  storage.getItem(KEY) === "yes" ? { micOn: false, micAtOpen: true } : {};

export function saveMicOff(storage: Pick<Storage, "setItem">, { micOn, micTaken, micAtOpen }: OverlayState): void {
  const off = micAtOpen && !micOn && !micTaken;
  storage.setItem(KEY, off ? "yes" : "no");
}
