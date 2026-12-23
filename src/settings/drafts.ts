// What the person typed in Settings and has not saved. Pages are drawn anew each time; this is put back into them.

type Box = HTMLInputElement | HTMLSelectElement;
/** The values of one form's boxes, by the form's `data-draft` name. */
type Values = Map<string, string[]>;

const formsIn = (page: HTMLElement): HTMLElement[] =>
  [...page.querySelectorAll<HTMLElement>("[data-draft]")].filter((form) => form.closest("[hidden]") === null);
const boxesIn = (form: HTMLElement): Box[] => [...form.querySelectorAll<Box>("select, input[type=text], input[type=password]")];
const nameOf = (form: HTMLElement): string => form.dataset["draft"] as string;

/** Whether the person sees text in this box that differs from what the form put there. */
const isUnsaved = (box: Box): boolean =>
  box instanceof HTMLInputElement && box.closest("[hidden]") === null && box.value !== box.defaultValue;

function read(page: HTMLElement): Values {
  const unsaved = formsIn(page).filter((form) => boxesIn(form).some(isUnsaved));
  return new Map(unsaved.map((form) => [nameOf(form), boxesIn(form).map(({ value }) => value)]));
}

function putBack(page: HTMLElement, values: Values): void {
  for (const form of formsIn(page)) {
    const typed = values.get(nameOf(form));
    if (typed === undefined) continue;
    boxesIn(form).forEach((box, i) => {
      box.value = typed[i] as string;
      // A form fills its other boxes when its provider is picked: they come after it and get their text next.
      if (box instanceof HTMLSelectElement) box.dispatchEvent(new Event("change"));
    });
  }
}

/** Remembers which box of which form has the cursor, and gives it back to that box of the page drawn anew. */
function keepCursor(page: HTMLElement): () => void {
  const box = document.activeElement;
  const form = formsIn(page).find((each) => each.contains(box));
  if (form === undefined || !(box instanceof HTMLInputElement)) return () => {};
  const [name, at, start, end] = [nameOf(form), boxesIn(form).indexOf(box), box.selectionStart, box.selectionEnd];
  return () => {
    const again = formsIn(page).filter((each) => nameOf(each) === name).flatMap(boxesIn)[at];
    if (!(again instanceof HTMLInputElement)) return;
    again.focus();
    again.setSelectionRange(start, end);
  };
}

/** Shows pages in `body`, for as long as the window is open each with the text typed into it. */
export class Drafts<Id> {
  private readonly values = new Map<Id, Values>();
  private shown: Id | null = null;

  constructor(private readonly body: HTMLElement) {}

  show(id: Id, page: HTMLElement[]): void {
    if (this.shown !== null) this.values.set(this.shown, read(this.body));
    const cursor = this.shown === id ? keepCursor(this.body) : () => {};
    this.shown = id;
    this.body.replaceChildren(...page);
    const typed = this.values.get(id);
    if (typed !== undefined) putBack(this.body, typed);
    this.values.delete(id);
    cursor();
  }

  /** What was typed into `form` is saved or given up, also in the form drawn after it when the page was left meanwhile. */
  forget(id: Id, form: HTMLElement): void {
    const name = nameOf(form);
    this.values.get(id)?.delete(name);
    if (this.shown !== id || form.isConnected) return;
    for (const again of formsIn(this.body)) if (nameOf(again) === name && again instanceof HTMLFormElement) again.reset();
  }
}
