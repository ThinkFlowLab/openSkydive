import { fill, textIn, type UiLocale, type UiText } from "../i18n";
import { el } from "./dom";

/** One entry of timers.json that rings. `due`: seconds since 1970. `at`: a minute on this computer's clock. Mirrors `Ring` in src-tauri/src/timers.rs. */
export interface Ring {
  id: string;
  kind: "timer" | "alarm" | "reminder";
  due?: number;
  at?: string;
  text: string;
  late: boolean;
}

/** `unread`: the timers' file, when it cannot be read. */
export interface Ringing {
  revision: number;
  rings: Ring[];
  unread: string | null;
}

export type AlarmAnswer = "stop" | "snooze" | "close";

export interface AlarmDeps {
  answer(answer: AlarmAnswer, revision: number): Promise<unknown>;
  tone: { play(repeats: boolean): Promise<void> | void; stop(): void };
  locale(): UiLocale;
  now(): Date;
}

function clock(ring: Ring, { locale, now }: AlarmDeps): string {
  const when = new Date(ring.due === undefined ? (ring.at as string) : ring.due * 1000);
  const today = when.toDateString() === now().toDateString();
  return new Intl.DateTimeFormat(locale(), { hour: "2-digit", minute: "2-digit", ...(today ? {} : { weekday: "short", day: "numeric", month: "short" }) }).format(when);
}

function row(name: string, detail: string): HTMLElement {
  return el("div", { class: "alarm-row" }, [el("div", { class: "alarm-name" }, [name]), el("div", { class: "alarm-detail" }, [detail])]);
}

/** Draws what rings, and sounds when something begins to. */
export function createAlarmView(root: HTMLElement, deps: AlarmDeps): (ringing: Ringing) => void {
  let known = new Set<string>();
  let latest = -1;
  let repeating = false;

  const ringRow = (ring: Ring, text: UiText["alarm"]): HTMLElement =>
    row(ring.text || text[ring.kind], ring.late ? fill(text.wasDue, { time: clock(ring, deps) }) : clock(ring, deps));

  const button = (label: string, answer: AlarmAnswer, note: HTMLElement, revision: number, look = "btn"): HTMLButtonElement => {
    const made = el("button", { class: look, type: "button", "data-answer": answer }, [label]);
    made.addEventListener("click", () => {
      if (revision !== latest) return;
      const buttons = root.querySelectorAll("button");
      buttons.forEach((button) => { button.disabled = true; });
      deps.tone.stop();
      deps.answer(answer, revision).catch((error: unknown) => {
        buttons.forEach((button) => { button.disabled = false; });
        note.textContent = fill(textIn(deps.locale()).alarm.notChanged, { error: String(error) });
      });
    });
    return made;
  };

  const sound = async (rings: Ring[], unread: boolean, note: HTMLElement): Promise<void> => {
    const keys = rings.map(({ id, due, at }) => JSON.stringify([id, due, at]));
    const active = rings.some((ring, n) => !ring.late && known.has(keys[n]!));
    const repeat = rings.some((ring, n) => !ring.late && !known.has(keys[n]!));
    if (unread) keys.push("unread");
    const fresh = keys.some((key) => !known.has(key));
    known = new Set(keys);
    if (!keys.length || (repeating && !active && !repeat)) deps.tone.stop();
    repeating = active || repeat;
    if (repeat || (fresh && !active)) {
      try {
        await deps.tone.play(repeat);
      } catch {
        note.textContent = textIn(deps.locale()).alarm.silent;
      }
    }
  };

  return ({ revision, rings, unread }) => {
    if (revision < latest) return;
    latest = revision;
    const text = textIn(deps.locale()).alarm;
    const note = el("div", { class: "alarm-note", role: "alert" });
    const rows = rings.map((ring) => ringRow(ring, text));
    if (unread !== null) rows.push(row(text.unread, fill(text.unreadDetail, { path: unread })));
    const buttons = [
      ...(rings.length > 0 ? [button(text.stop, "stop", note, revision, "btn primary"), button(text.snooze, "snooze", note, revision)] : []),
      ...(unread === null ? [] : [button(text.close, "close", note, revision)]),
    ];
    root.replaceChildren(el("div", { class: "glass alarm", role: "alertdialog", "aria-label": "openSkydive" }, [el("div", { class: "alarm-rows" }, rows), note, el("div", { class: "alarm-buttons" }, buttons)]));
    void sound(rings, unread !== null, note);
  };
}
