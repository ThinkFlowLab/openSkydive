// What the person typed in Settings and has not saved. Pages are drawn anew each time; this is put back into them.

type Box = HTMLInputElement | HTMLSelectElement;
/** The values of one form's boxes, by the form's `data-draft` name. */
type Values = Map<string, string[]>;

const formsIn = (page: HTMLElement): HTMLElement[] =>
  [...page.querySelectorAll<HTMLElement>("[data-draft]")].filter((form) => form.closest("[hidden]") === null);
const boxesIn = (form: HTMLElement): Box[] => [...form.querySelectorAll<Box>("select, input[type=text], input[type=password]")];
const nameOf = (form: HTMLElement): string => form.dataset["draft"] as string;
const named = (form: HTMLElement): string => `[data-draft="${nameOf(form)}"]`;

/** Whether the person sees text in this box that differs from what the form put there. */
const isUnsaved = (box: Box): boolean =>
  box instanceof HTMLInputElement && box.closest("[hidden]") === null && box.value !== box.defaultValue;

/** `data-unsaved`: the form itself says that something was begun in it. */
export const hasUnsaved = (form: HTMLElement): boolean => form.hasAttribute("data-unsaved") || boxesIn(form).some(isUnsaved);

function read(page: HTMLElement): Values {
  const unsaved = formsIn(page).filter(hasUnsaved);
  return new Map(unsaved.map((form) => [nameOf(form), boxesIn(form).map(({ value }) => value)]));
}

function putBack(page: HTMLElement, values: Values): void {
  for (const form of formsIn(page)) {
    const typed = values.get(nameOf(form));
    if (typed === undefined) continue;
    form.closest("details")?.setAttribute("open", ""); // a key put back out of sight could not be seen or cleared
    boxesIn(form).forEach((box, i) => {
      box.value = typed[i] as string;
      // A form fills its other boxes when its provider is picked: they come after it and get their text next.
      box.dispatchEvent(new Event("change"));
    });
  }
}

/** Remembers which box of which form has the cursor, and gives it back to that box of the page drawn anew. */
function keepCursor(page: HTMLElement): () => void {
  const box = page.querySelector<HTMLInputElement>("[data-draft] input[type=text]:focus, [data-draft] input[type=password]:focus");
  if (box === null) return () => {};
  const form = box.closest("[data-draft]") as HTMLElement;
  const [at, start, end] = [boxesIn(form).indexOf(box), box.selectionStart, box.selectionEnd];
  return () => {
    const again = boxesIn(page.querySelector(named(form)) as HTMLElement)[at] as HTMLInputElement;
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

  /** What was typed into `form` is saved or given up. `redraw` is called when its page was left and opened again meanwhile. */
  forget(id: Id, form: HTMLElement, redraw: () => void): void {
    this.values.get(id)?.delete(nameOf(form));
    const again = this.body.querySelector<HTMLFormElement>(named(form));
    if (again === null || again === form) return;
    again.reset();
    redraw();
  }
}
