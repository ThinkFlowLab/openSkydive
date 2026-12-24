import type { Intent } from "../core/intent";
import type { OverlayState } from "../core/overlayState";
import { routeKey } from "../core/shortcutRouter";
import { defaultBindings, forInputMethod, keyLabels, keysOf, NO_KEY_LABELS, type Bindings, type ComposingKey, type KeyLabels, type KeyPress, type Platform } from "../core/shortcuts";
import type { Settings } from "../settings/api";
import type { Invoker } from "./shellSync";

/** Where the bar reads its shortcuts from. */
export interface ShortcutSource {
  readonly platform: Platform;
  bindings(): Promise<Bindings>;
  showHints(): Promise<boolean>;
}

export async function shellShortcuts(shell: Invoker): Promise<ShortcutSource> {
  const platform = (await shell.invoke("platform")) as Platform;
  return {
    platform,
    bindings: async () => (await shell.invoke("get_bindings")) as Bindings,
    showHints: async () => ((await shell.invoke("get_settings")) as Settings).showShortcutHints,
  };
}

/** The browser preview has no shell: Mac defaults, hints on. */
export function previewShortcuts(): ShortcutSource {
  return { platform: "mac", bindings: async () => defaultBindings("mac"), showHints: async () => true };
}

/** The overlay as the panel keys need it. `Controller` is one. */
export interface KeyTarget {
  readonly current: OverlayState;
  /** Stands for the latest pause when something else than Pause made it: another object each time. */
  readonly pausedUnasked: object | null;
  handle(intent: Intent): void;
}

const MODIFIERS = [["Control", "ctrlKey"], ["Alt", "altKey"], ["Shift", "shiftKey"], ["Meta", "metaKey"]] as const;

/** The bar's shortcuts as last read: the key caps it draws and the panel keys it answers. */
export class PanelKeys {
  /** The modifier keys held down, each by its code, with the latest unasked pause when it went down. */
  private readonly held = new Map<string, { key: string; pause: object | null }>();

  private constructor(
    private readonly source: ShortcutSource,
    private bindings: Bindings,
    private showHints: boolean,
  ) {}

  static async load(source: ShortcutSource): Promise<PanelKeys> {
    return new PanelKeys(source, await source.bindings(), await source.showHints());
  }

  async reload(): Promise<void> {
    this.bindings = await this.source.bindings();
    this.showHints = await this.source.showHints();
  }

  labels(): KeyLabels {
    return this.showHints ? keyLabels(this.bindings, this.source.platform) : NO_KEY_LABELS;
  }

  /** Answers a key pressed while the panel has the keyboard. A key that means nothing now reaches the page. */
  press(event: KeyPress & ComposingKey & Pick<KeyboardEvent, "preventDefault" | "repeat"> & { target?: EventTarget | null }, target: KeyTarget): void {
    if (!event.repeat && !this.held.has(event.code) && MODIFIERS.some(([key]) => key === event.key)) {
      this.held.set(event.code, { key: event.key, pause: target.pausedUnasked });
    }
    if (this.source.platform === "windows" && event.ctrlKey && !event.altKey && !event.metaKey && !event.shiftKey &&
        (event.code === "KeyY" || event.code === "Backspace") && event.target instanceof HTMLElement &&
        (event.code === "KeyY" && event.target.matches("input,textarea") ||
          event.target instanceof HTMLTextAreaElement && event.target.value.length > 0 ||
          event.target instanceof HTMLInputElement && event.target.value.length > 0 || event.target.isContentEditable)) return;
    const pressed = forInputMethod(event) ? null : keysOf(event);
    const intent = pressed === null ? null : routeKey(pressed, this.bindings, this.source.platform, target.current);
    if (intent === null) return;
    event.preventDefault();
    target.handle(intent.type === "resume" && this.heldSinceBefore(target.pausedUnasked, event) ? { type: "pause" } : intent);
  }

  release(event: Pick<KeyboardEvent, "code">): void {
    this.held.delete(event.code);
  }

  /** The panel lost the keyboard: it is not told when a key held now is let go of. */
  forget(): void {
    this.held.clear();
  }

  /**
   * Whether a modifier of this shortcut may have been down before that pause, and so have made it: the shortcut then
   * still means Pause. One whose press the panel did not see counts too.
   */
  private heldSinceBefore(pause: object | null, event: KeyPress): boolean {
    if (pause === null) return false;
    const held = [...this.held.values()];
    return MODIFIERS.some(([key, flag]) => {
      const down = held.filter((one) => one.key === key);
      return event[flag] && (down.length === 0 || down.some((one) => one.pause !== pause));
    });
  }
}
