import { reasonOf } from "../core/said";
import { keysLabel } from "../core/shortcuts";
import { fill, textIn, type UiLocale } from "../i18n";
import { el } from "../ui/dom";
import type { SettingsApi } from "./api";

type NoticeCalls = Pick<SettingsApi, "bindings" | "keyTrouble" | "platform" | "openReleaseNotes">;

/** The key that opens the bar now, as this system writes it; empty where none does. */
async function openingKey(api: NoticeCalls): Promise<string> {
  const { open } = await api.keyTrouble();
  const keys = open === null ? (await api.bindings()).toggle : open.instead;
  return keys ? keysLabel(keys, api.platform()) : "";
}

/** Says after an update that this version runs and how to open it, since the app starts without a window. */
export async function updatedNotice(version: string, api: NoticeCalls, locale: UiLocale, closed: () => void): Promise<HTMLElement> {
  const text = textIn(locale);
  const { updated } = text.settings.updates;
  const keys = await openingKey(api);
  const close = el("button", { type: "button", class: "close", "aria-label": text.bar.buttons.dismiss.label }, ["×"]);
  const whatsNew = el("button", { type: "button", class: "btn link" }, [updated.whatsNew]);
  const notice = el("div", { class: "updated", "data-part": "updated", role: "status" }, [
    el("strong", {}, [fill(updated.title, { version })]),
    close,
    el("p", {}, [keys === "" ? updated.readyNoKey : fill(updated.ready, { keys })]),
    whatsNew,
  ]);
  close.addEventListener("click", () => {
    closed();
    notice.remove();
  });
  whatsNew.addEventListener("click", () => {
    notice.querySelector("[role=alert]")?.remove();
    api.openReleaseNotes().catch((error: unknown) => notice.append(el("p", { role: "alert", class: "alert" }, [reasonOf(error, locale)])));
  });
  return notice;
}
