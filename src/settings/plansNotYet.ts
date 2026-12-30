// The plans of other providers that people ask for. No provider in the list stands for them, and nothing can pick them.
import { reasonOf } from "../core/said";
import { fillParts, textIn, type UiLocale } from "../i18n";
import { el, setText } from "../ui/dom";

export const PLANS_NOT_YET = ["Claude plan", "Gemini plan"] as const;

/** These words about them, with a way to the repository in the place of `{link}`. */
export function plansNote(openRepository: () => Promise<void>, locale: UiLocale, words: string): HTMLElement {
  const { repository } = textIn(locale).onboarding;
  const link = el("button", { type: "button", class: "inline-link" }, [repository]);
  const error = el("span", { class: "alert", role: "alert" });
  const note = el("span", { class: "hint", "data-part": "plans-not-yet" }, fillParts(words, { link }));
  link.addEventListener("click", (event) => {
    event.preventDefault(); // in a label, a click also goes to the label's field
    error.remove();
    openRepository().catch((failure: unknown) => {
      setText(error, reasonOf(failure, locale));
      note.append(error);
    });
  });
  return note;
}
