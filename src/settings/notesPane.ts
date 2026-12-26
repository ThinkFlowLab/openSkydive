import { el } from "../ui/dom";
import { reasonOf } from "../core/said";
import { fill, textIn, type UiLocale } from "../i18n";
import type { AppNotes, NotesApi } from "./api";

/** The Settings pane that adds and removes notes for one app, and turns sending them off. */
export async function notesPane(into: HTMLElement, api: NotesApi, locale: UiLocale): Promise<void> {
  const text = textIn(locale).settings.notes;
  const list = el("ul", { "data-part": "app-notes", class: "history" });
  const never = el("input", { type: "checkbox" });
  const app = el("input", { type: "text" });
  const note = el("input", { type: "text" });
  const add = el("button", { type: "button", class: "btn primary" }, [text.add]);

  let shown: AppNotes | null = null;

  /** Shows the notes a change returns; on refusal, the reason and the notes as they were before it. */
  const apply = async (change: Promise<AppNotes>): Promise<boolean> => {
    into.querySelector("[role=alert]")?.remove();
    try {
      draw(await change);
      return true;
    } catch (error) {
      if (shown !== null) draw(shown);
      const reason = el("p", { role: "alert", class: "alert" }, [reasonOf(error, locale)]);
      into.append(reason);
      reason.scrollIntoView({ block: "nearest" });
      return false;
    }
  };

  const draw = (notes: AppNotes): void => {
    shown = notes;
    never.checked = notes.neverSend;
    if (notes.apps.length === 0) return void list.replaceChildren(el("li", { class: "empty" }, [text.empty]));
    list.replaceChildren(
      ...notes.apps.map(({ app: name, notes: texts }) =>
        el("li", {}, [
          el("span", { class: "request" }, [name]),
          ...texts.map((kept, index) => {
            const remove = el("button", { type: "button", class: "btn link", "aria-label": fill(text.removeNamed, { note: kept, app: name }) }, [text.remove]);
            remove.addEventListener("click", () => void apply(api.removeAppNote(name, index)));
            return el("span", { class: "summary" }, [kept, " ", remove]);
          }),
        ]),
      ),
    );
  };

  never.addEventListener("change", () => void apply(api.setNeverSendNotes(never.checked)));
  add.addEventListener("click", async () => {
    if (await apply(api.addAppNote(app.value, note.value))) note.value = "";
  });

  const row = (draft: string, { label, help }: { label: string; help: string }, control: HTMLElement): HTMLElement =>
    el("label", { class: "field-row", "data-draft": draft }, [el("span", { class: "label" }, [label]), control, el("span", { class: "hint" }, [help])]);

  into.append(el("p", { class: "hint" }, [text.about]), list, row("App", text.app, app), row("Note", text.note, note), add, row("Never send notes", text.never, never));
  // Every change reads the file first, so none can succeed while it cannot be read.
  const readable = await apply(api.appNotes());
  never.disabled = add.disabled = !readable;
}
