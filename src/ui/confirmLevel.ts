import { confirmLevelOf, isRunning, type ConfirmLevel, type OverlayState } from "../core/overlayState";
import { reasonOf } from "../core/said";
import { fill, textIn, type UiLocale } from "../i18n";
import { el, setAttr, setShown, setText } from "./dom";
import { icon } from "./icons";

/** Saves one confirmation level through the app's settings path; rejects with what could not be saved. */
export type SaveConfirmation = (level: ConfirmLevel) => Promise<void>;

/** Tells the shell whether the sheet holds the keyboard's Escape handling. */
export type SheetOpenChange = (open: boolean) => void;

/** The shell forwards an Escape press it took as a global shortcut to the open sheet with this event. */
export const CONFIRM_SHEET_ESCAPE = "openskydive:confirm-sheet-escape";

const LEVELS: readonly ConfirmLevel[] = ["off", "risky", "all"];
const rank = (level: ConfirmLevel): number => LEVELS.indexOf(level);

/** How long the downgrade button refuses a press after it appears, so a double click cannot lower the level. */
export const DOWNGRADE_ARM_MS = 300;

let nextId = 0;

const setDisabled = (button: HTMLButtonElement, disabled: boolean): void => {
  if (button.disabled !== disabled) button.disabled = disabled;
};

/**
 * The bar's confirmation-level control: a compact trigger that shows the current level, and an in-flow sheet with
 * three explicit choices. Upgrades save at once; lowering the level needs a second, deliberate confirmation.
 */
export class ConfirmLevelControl {
  readonly trigger: HTMLButtonElement;
  readonly sheet: HTMLElement;
  private readonly wide: HTMLElement;
  private readonly short: HTMLElement;
  private readonly title: HTMLElement;
  private readonly closeButton: HTMLButtonElement;
  private readonly optionsGroup: HTMLElement;
  private readonly optionParts = new Map<ConfirmLevel, { button: HTMLButtonElement; label: HTMLElement; help: HTMLElement }>();
  private readonly downgrade: HTMLElement;
  private readonly warning: HTMLElement;
  private readonly cancel: HTMLButtonElement;
  private readonly apply: HTMLButtonElement;
  private readonly note: HTMLElement;
  private readonly error: HTMLElement;
  private readonly said: HTMLElement;
  private level: ConfirmLevel = "off";
  private locale: UiLocale = "en";
  private open = false;
  private pending: ConfirmLevel | null = null;
  private saving = false;
  private early = true;
  private running = false;
  private errorText = "";
  private armTimer: number | undefined;
  private lastConfirmId = "";
  private sheetHost: HTMLElement | null = null;
  private sheetBefore: Node | null = null;
  private triggerHost: HTMLElement | null = null;
  private triggerBefore: Node | null = null;

  constructor(
    private readonly save: SaveConfirmation | undefined,
    private readonly onSheetOpen?: SheetOpenChange,
  ) {
    const id = `confirm-level-${++nextId}`;
    const titleId = `${id}-title`;
    const sheetId = `${id}-sheet`;
    this.trigger = el("button", {
      type: "button",
      class: "confirm-level",
      "data-part": "confirm-level",
      "aria-haspopup": "true",
      "aria-expanded": "false",
      "aria-controls": sheetId,
    });
    this.wide = el("span", { class: "confirm-wide" });
    this.short = el("span", { class: "confirm-short" });
    this.trigger.append(icon("shield"), this.wide, this.short);
    this.trigger.addEventListener("click", () => (this.open ? this.close(true) : this.openSheet()));
    this.trigger.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && this.open) {
        event.preventDefault();
        event.stopPropagation();
        this.dismissOnEscape();
      }
    });

    this.title = el("span", { class: "confirm-title", id: titleId });
    this.closeButton = el("button", { type: "button", class: "confirm-close" }, [icon("dismiss")]);
    this.closeButton.addEventListener("click", () => this.close(true));
    this.optionsGroup = el("div", { class: "confirm-options", role: "group", "aria-labelledby": titleId });
    for (const level of LEVELS) {
      const label = el("span", { class: "confirm-option-label" });
      const help = el("span", { class: "confirm-option-help" });
      const check = el("span", { class: "confirm-option-check", "aria-hidden": "true" }, [icon("check")]);
      const button = el("button", { type: "button", class: "confirm-option", "data-level": level, "aria-pressed": "false" }, [label, help, check]);
      button.addEventListener("click", () => this.choose(level));
      this.optionParts.set(level, { button, label, help });
      this.optionsGroup.append(button);
    }

    this.warning = el("p", { class: "confirm-warning-text" });
    this.cancel = el("button", { type: "button", class: "btn confirm-cancel" });
    this.apply = el("button", { type: "button", class: "btn confirm-apply" });
    this.cancel.addEventListener("click", () => this.cancelDowngrade(true));
    this.apply.addEventListener("click", () => {
      if (this.early || this.saving || this.pending === null) return;
      void this.commit(this.pending);
    });
    this.downgrade = el("div", { class: "confirm-downgrade", hidden: "" }, [this.warning, el("div", { class: "confirm-actions" }, [this.cancel, this.apply])]);
    this.note = el("p", { class: "confirm-note" });
    this.error = el("p", { class: "confirm-error", role: "alert", hidden: "" });
    this.said = el("p", { class: "sr-only", "data-part": "confirm-level-said", role: "status" });
    this.sheet = el("section", { class: "confirm-sheet", "data-part": "confirm-sheet", id: sheetId, "aria-labelledby": titleId, hidden: "" }, [
      el("div", { class: "confirm-head" }, [this.title, this.closeButton]),
      this.optionsGroup,
      this.downgrade,
      this.note,
      this.error,
    ]);
    this.sheet.addEventListener("keydown", (event) => {
      if (event.key !== "Escape") return;
      event.preventDefault();
      event.stopPropagation();
      this.dismissOnEscape();
    });
    window.addEventListener(CONFIRM_SHEET_ESCAPE, () => this.dismissOnEscape());
    this.render();
  }

  /** Moves the trigger into the row or header that currently owns it, before `before` when given. */
  mountTrigger(host: HTMLElement, before: Node | null = null): void {
    this.triggerHost = host;
    this.triggerBefore = before;
    this.attachTrigger();
  }

  /** Says where the sheet opens, before `before` when that node is in `host`; a closed sheet stays out of the page. */
  mountSheet(host: HTMLElement, before: Node | null = null): void {
    this.sheetHost = host;
    this.sheetBefore = before;
    this.attachSaid();
    if (this.open) this.attachSheet();
  }

  /** Shows the level stored in settings and follows changes made in Settings or on the bar. */
  update(state: OverlayState): void {
    const next = confirmLevelOf(state.confirmRisky, state.confirmAll);
    const changed = next !== this.level;
    this.level = next;
    this.locale = state.uiLocale;
    this.running = isRunning(state.phase);
    const unavailable = state.hands !== null;
    if (unavailable) {
      this.close(false);
      if (this.trigger.parentElement !== null) this.trigger.remove();
    } else {
      this.attachTrigger();
    }
    const confirmId = state.phase === "confirm" ? (state.confirm?.id ?? "") : "";
    if (confirmId !== this.lastConfirmId) {
      if (this.open) this.close(false);
      this.lastConfirmId = confirmId;
    }
    if (this.open && (state.phase === "done" || state.phase === "failed" || state.phase === "stopped")) this.close(false);
    if (this.open && changed && this.pending !== null && !this.saving) this.cancelDowngrade(this.sheet.contains(document.activeElement));
    if (this.save === undefined && this.open) this.close(false);
    setDisabled(this.trigger, this.save === undefined);
    this.render();
  }

  /** Closes the sheet, optionally returning the keyboard to the trigger. */
  close(returnFocus: boolean): void {
    const wasOpen = this.open;
    this.setOpen(false);
    this.pending = null;
    this.errorText = "";
    this.clearArm();
    this.render();
    if (returnFocus && wasOpen && this.trigger.isConnected) this.trigger.focus();
  }

  private openSheet(): void {
    if (this.save === undefined) return;
    this.setOpen(true);
    this.pending = null;
    this.errorText = "";
    this.clearArm();
    this.render();
    this.attachSheet();
    this.optionParts.get(this.level)?.button.focus();
  }

  private setOpen(open: boolean): void {
    if (this.open === open) return;
    this.open = open;
    this.onSheetOpen?.(open);
  }

  private dismissOnEscape(): void {
    if (!this.open) return;
    if (this.pending !== null) this.cancelDowngrade(true);
    else this.close(true);
  }

  private choose(level: ConfirmLevel): void {
    if (this.saving || this.save === undefined) return;
    if (level === this.level) {
      this.close(true);
      return;
    }
    if (rank(level) < rank(this.level)) {
      this.showDowngrade(level);
      return;
    }
    void this.commit(level);
  }

  private showDowngrade(target: ConfirmLevel): void {
    this.pending = target;
    this.errorText = "";
    this.early = true;
    this.clearArm();
    this.armTimer = window.setTimeout(() => {
      this.armTimer = undefined;
      if (this.pending !== target) return;
      this.early = false;
      this.render();
    }, DOWNGRADE_ARM_MS);
    this.render();
    this.cancel.focus();
  }

  private cancelDowngrade(focusTarget: boolean): void {
    const target = this.pending;
    this.pending = null;
    this.errorText = "";
    this.clearArm();
    this.render();
    if (focusTarget) (target === null ? this.optionParts.get(this.level) : this.optionParts.get(target))?.button.focus();
  }

  private async commit(target: ConfirmLevel): Promise<void> {
    if (this.save === undefined || this.saving) return;
    this.saving = true;
    this.errorText = "";
    this.render();
    try {
      await this.save(target);
      this.saving = false;
      this.pending = null;
      this.setOpen(false);
      this.clearArm();
      this.render();
      const t = textIn(this.locale).bar.confirmLevel;
      setText(this.said, fill(this.running ? t.savedNext : t.saved, { level: t.levels[target].label }));
      if (this.trigger.isConnected) this.trigger.focus();
    } catch (error) {
      this.saving = false;
      const t = textIn(this.locale).bar.confirmLevel;
      this.errorText = fill(t.saveFailed, { reason: reasonOf(error, this.locale) });
      this.render();
    }
  }

  private clearArm(): void {
    if (this.armTimer !== undefined) window.clearTimeout(this.armTimer);
    this.armTimer = undefined;
    this.early = true;
  }

  private render(): void {
    const t = textIn(this.locale).bar.confirmLevel;
    const current = t.levels[this.level];
    setText(this.wide, current.wide);
    setText(this.short, current.short);
    const tip = fill(t.trigger, { level: current.label });
    setAttr(this.trigger, "aria-label", tip);
    setAttr(this.trigger, "title", tip);
    setAttr(this.trigger, "data-chip", tip);
    setAttr(this.trigger, "data-level", this.level);
    setAttr(this.trigger, "aria-expanded", String(this.open));
    setAttr(this.trigger, "aria-controls", this.sheet.id);
    setAttr(this.closeButton, "aria-label", t.close);
    setAttr(this.closeButton, "title", t.close);
    setText(this.title, this.pending === null ? t.name : t.downgrade.title);
    setAttr(this.optionsGroup, "aria-label", t.name);
    for (const level of LEVELS) {
      const parts = this.optionParts.get(level);
      if (parts === undefined) continue;
      const text = t.levels[level];
      setText(parts.label, text.label);
      setText(parts.help, text.help);
      setAttr(parts.button, "aria-pressed", String(level === this.level));
      setDisabled(parts.button, this.saving || this.save === undefined);
    }
    setShown(this.optionsGroup, this.pending === null);
    setShown(this.downgrade, this.pending !== null);
    if (this.pending !== null) {
      const target = t.levels[this.pending];
      setText(this.warning, fill(t.downgrade.body, { from: current.label, to: target.label }));
      setText(this.cancel, t.downgrade.cancel);
      setText(this.apply, fill(t.change, { level: target.label }));
      setDisabled(this.apply, this.saving || this.save === undefined);
      setAttr(this.apply, "data-early", this.early ? "true" : null);
    }
    setDisabled(this.cancel, this.saving);
    setDisabled(this.closeButton, this.saving);
    setText(this.note, t.note);
    setShown(this.note, this.running);
    setText(this.error, this.errorText);
    setShown(this.error, this.errorText !== "");
    setAttr(this.sheet, "aria-busy", String(this.saving));
    setShown(this.sheet, this.open);
    if (this.open) this.attachSheet();
    else this.detachSheet();
  }

  private attachTrigger(): void {
    const host = this.triggerHost;
    if (host === null || this.trigger.parentElement === host) return;
    const before = this.triggerBefore !== null && this.triggerBefore.parentElement === host ? this.triggerBefore : null;
    host.insertBefore(this.trigger, before);
  }

  private attachSheet(): void {
    const host = this.sheetHost;
    if (host === null || this.sheet.parentElement === host) return;
    const before = this.sheetBefore !== null && this.sheetBefore.parentElement === host ? this.sheetBefore : null;
    host.insertBefore(this.sheet, before);
  }

  private attachSaid(): void {
    const host = this.sheetHost;
    if (host === null || this.said.parentElement === host) return;
    host.append(this.said);
  }

  private detachSheet(): void {
    if (this.sheet.parentElement !== null) this.sheet.remove();
  }
}
