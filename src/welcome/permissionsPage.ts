// The setup page for macOS: both permissions in one list, checked while the page is open, and a reset for a stuck switch.
import { fill, type OnboardingText, type UiLocale } from "../i18n";
import { reasonOf } from "../core/said";
import { el, setText } from "../ui/dom";

export interface Permissions {
  accessibility: boolean;
  screen: boolean;
}
export type Permission = keyof Permissions;

export interface PermissionsApi {
  /** Rejects with a message a person can read when the agent is not set up. */
  permissions(): Promise<Permissions>;
  /** Opens System Settings at the first missing permission, with the helper's guide beside it. */
  openGuide(): Promise<void>;
  /** Forgets what macOS granted the helper for this permission, so it can be turned on again. */
  resetPermission(permission: Permission): Promise<void>;
}

export interface Timer {
  every(ms: number, fn: () => void): () => void;
  after(ms: number, fn: () => void): void;
}

/** How often the page asks whether a permission was turned on. */
export const POLL_MS = 1000;
/** How long the finished list shows before the next page. */
export const ADVANCE_MS = 600;
/** How long the page waits before it offers to reset a switch that is on but grants nothing. */
export const STALE_MS = 15000;
/** The helper that System Settings lists, since it is what sees and clicks. */
const HELPER = "Jiuwen CUA";
/** In the order the guide opens them. */
const ORDER = ["accessibility", "screen"] as const;

/** The first permission that is off, which is the one System Settings opens at. */
export const firstMissing = (granted: Permissions): Permission | null => {
  if (!granted.accessibility) return "accessibility";
  return granted.screen ? null : "screen";
};

export interface PermissionsOptions {
  granted: Permissions;
  copy: OnboardingText;
  locale: UiLocale;
  timer: Timer;
  /** Not now, and Back where there is a page before. */
  buttons: HTMLButtonElement[];
  isCurrent(): boolean;
  /** Told what is granted each time that was read. */
  read(now: Permissions): void;
  /** Called a moment after both are on. */
  next(): void;
}

function openButton(copy: OnboardingText, onClick: () => void): HTMLButtonElement {
  const node = el("button", { type: "button", class: "btn primary" }, [copy.openSystemSettings]);
  node.addEventListener("click", onClick);
  return node;
}

/** One permission: what it is for, and that it is on, the button that opens it, or that it comes next. */
function permissionRow(each: Permission, granted: Permissions, copy: OnboardingText, openGuide: () => void): HTMLElement {
  const state = granted[each]
    ? el("span", { class: "ok" }, [copy.permissionOn])
    : each === firstMissing(granted) ? openButton(copy, openGuide) : el("span", { class: "hint" }, [copy.permissionNext]);
  const { name, why } = copy.permissionRows[each];
  return el("li", { "data-permission": each }, [el("div", {}, [el("strong", {}, [name]), el("span", {}, [why])]), state]);
}

/** The page's nodes, and `stop`, which ends its checks. */
export function permissionsPage(api: PermissionsApi, options: PermissionsOptions): { nodes: HTMLElement[]; stop: () => void } {
  const { copy, locale, timer } = options;
  const list = el("ul", { class: "permissions" });
  const status = el("p", { class: "status", role: "status" });
  const stale = el("div", { class: "stale" });
  const alert = el("p", { class: "alert", role: "alert" });
  /** Undefined until the list is drawn. */
  let waitingFor: Permission | null | undefined;

  /** Kept apart from `alert`, which each reading of the permissions clears. */
  const guideAlert = el("p", { class: "alert", role: "alert" });
  const openGuide = (): void => {
    setText(guideAlert, "");
    void api.openGuide().catch((failure: unknown) => setText(guideAlert, reasonOf(failure, locale)));
  };

  function draw(granted: Permissions): void {
    const missing = firstMissing(granted);
    if (missing === waitingFor) return;
    waitingFor = missing;
    list.replaceChildren(...ORDER.map((each) => permissionRow(each, granted, copy, openGuide)));
    stale.replaceChildren();
    if (missing === null) return void status.replaceChildren(el("span", { class: "ok" }, [copy.doneCheck]));
    status.replaceChildren(el("span", { class: "spinner" }), fill(copy.waitingFor, { name: copy.permissionRows[missing].name }));
    timer.after(STALE_MS, () => {
      if (options.isCurrent() && waitingFor === missing) stale.replaceChildren(...staleOffer(api, missing, copy, locale));
    });
  }

  const stop = timer.every(POLL_MS, () => {
    void api.permissions().then(
      (now) => {
        if (!options.isCurrent()) return;
        setText(alert, "");
        options.read(now);
        draw(now);
        if (firstMissing(now) !== null) return;
        stop();
        timer.after(ADVANCE_MS, options.next);
      },
      (failure: unknown) => setText(alert, reasonOf(failure, locale)),
    );
  });
  draw(options.granted);
  return {
    nodes: [
      el("h1", {}, [copy.permissionsTitle]),
      el("p", {}, [fill(copy.permissionsLead, { helper: HELPER })]),
      list,
      status,
      el("p", { class: "hint" }, [copy.dragHint]),
      stale,
      guideAlert,
      alert,
      el("div", { class: "actions" }, options.buttons),
    ],
    stop,
  };
}

/** What the page shows when a switch may be on for another build of the helper. */
function staleOffer(api: PermissionsApi, permission: Permission, copy: OnboardingText, locale: UiLocale): HTMLElement[] {
  const note = el("p", { class: "hint" }, [fill(copy.staleNote, { helper: HELPER })]);
  const error = el("p", { class: "alert", role: "alert" });
  const reset = el("button", { type: "button", class: "btn" }, [copy.resetAndAskAgain]);
  reset.addEventListener("click", () => void run());
  async function run(): Promise<void> {
    reset.disabled = true;
    error.textContent = "";
    try {
      await api.resetPermission(permission);
      note.textContent = fill(copy.resetDone, { helper: HELPER });
      await api.openGuide();
    } catch (failure) {
      error.textContent = reasonOf(failure, locale);
    }
    reset.disabled = false;
  }
  return [note, el("div", { class: "actions" }, [reset]), error];
}
