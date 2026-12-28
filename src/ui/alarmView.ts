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
  tone: { finishRepeats(): void; repeating(): boolean; play(repeats: boolean): Promise<void> | void; stop(): void };
  locale(): UiLocale;
  now(): Date;
}

function clock(ring: Ring, { locale, now }: AlarmDeps): string {
  const current = now();
  // Local Date construction moves a skipped wall minute into the next hour.
  const wall = ring.due === undefined;
  const when = wall ? new Date(ring.at + ":00Z") : new Date(ring.due! * 1000);
  const today = wall
    ? when.getUTCFullYear() === current.getFullYear() && when.getUTCMonth() === current.getMonth() && when.getUTCDate() === current.getDate()
    : when.toDateString() === current.toDateString();
  return new Intl.DateTimeFormat(locale(), {
    hour: "2-digit", minute: "2-digit",
    ...(wall ? { timeZone: "UTC" } : {}),
    ...(today ? {} : { weekday: "short", day: "numeric", month: "short" }),
  }).format(when);
}

function row(name: string, detail: string): HTMLElement {
  return el("div", { class: "alarm-row" }, [el("div", { class: "alarm-name" }, [name]), el("div", { class: "alarm-detail" }, [detail])]);
}

export function alarmRetry(root: HTMLElement, locale: UiLocale, refresh: () => void): void {
  const button = el("button", { class: "btn primary alarm-retry" }, [textIn(locale).alarm.retry]);
  button.onclick = () => {
    button.remove();
    refresh();
  };
  const note = root.querySelector(".alarm-note");
  if (note) note.before(button);
  else root.append(button);
}

/** Draws what rings, and sounds when something begins to. */
export function createAlarmView(root: HTMLElement, deps: AlarmDeps): (ringing: Ringing) => void {
  let latest = Number.NEGATIVE_INFINITY;

  const ringRow = (ring: Ring, text: UiText["alarm"]): HTMLElement =>
    row(ring.text || text[ring.kind], ring.late ? fill(text.wasDue, { time: clock(ring, deps) }) : clock(ring, deps));

  const audio = document.createTextNode("");
  const sound = alarmSound(deps);

  return ({ revision, rings, unread }) => {
    if (revision <= latest) return;
    latest = revision;
    const text = textIn(deps.locale()).alarm;
    if (audio.data) audio.data = text.silent;
    const answer = document.createTextNode("");
    const note = el("div", { class: "alarm-note", role: "alert" }, [answer, audio]);
    const rows = rings.map((ring) => ringRow(ring, text));
    if (unread !== null) rows.push(row(text.unread, fill(text.unreadDetail, { path: unread })));
    const buttons = [
      ...(rings.length > 0 ? [button(root, deps, text.stop, "stop", answer, revision, "btn primary"), button(root, deps, text.snooze, "snooze", answer, revision)] : []),
      ...(unread === null ? [] : [button(root, deps, text.close, "close", answer, revision)]),
    ];
    root.replaceChildren(el("div", { class: "glass alarm", role: "alertdialog", "aria-label": "openSkydive" }, [el("div", { class: "alarm-rows" }, rows), note, el("div", { class: "alarm-buttons" }, buttons)]));
    void sound(rings, unread !== null, audio);
  };
}

function button(root: HTMLElement, deps: AlarmDeps, label: string, answer: AlarmAnswer, note: Text, revision: number, look = "btn"): HTMLButtonElement {
  const made = el("button", { class: look, type: "button", "data-answer": answer }, [label]);
  made.addEventListener("click", () => {
    if (!root.contains(made)) return;
    const buttons = root.querySelectorAll<HTMLButtonElement>("button[data-answer]");
    buttons.forEach((button) => { button.disabled = true; });
    if (answer !== "close") deps.tone.stop();
    deps.answer(answer, revision).catch((error: unknown) => {
      buttons.forEach((button) => { button.disabled = false; });
      note.textContent = fill(textIn(deps.locale()).alarm.notChanged, { error: String(error) }) + " ";
    });
  });
  return made;
}

async function play(deps: AlarmDeps, repeat: boolean, note: Text): Promise<void> {
  note.data = "";
  try {
    await deps.tone.play(repeat);
  } catch {
    note.textContent = textIn(deps.locale()).alarm.silent;
  }
}

function alarmSound(deps: AlarmDeps) {
  let known = new Set<string>();
  let repeating = false;

  return async (rings: Ring[], unread: boolean, note: Text): Promise<void> => {
    const keys = rings.map(({ id, due, at }) => JSON.stringify([id, due, at]));
    const onTime = keys.filter((_, n) => !rings[n]!.late);
    const active = onTime.some((key) => known.has(key)) && deps.tone.repeating();
    const repeat = onTime.some((key) => !known.has(key));
    if (unread) keys.push("unread");
    const fresh = keys.some((key) => !known.has(key));
    known = new Set(keys);
    const finished = repeating && !onTime.length;
    if (!keys.length) {
      deps.tone.stop();
      note.data = "";
    } else if (finished) deps.tone.finishRepeats();
    repeating = Boolean(onTime.length);
    if (repeat || (fresh && !active)) await play(deps, repeat, note);
  };
}
