import { el } from "../ui/dom";
import type { Draw, StoredSettings } from "./storedSettings";

/** Fills a page. `whenBack` takes what looks again, on the way back to a page with unsaved text, at what the page read outside the stored settings. */
export type Fill = (into: HTMLElement, whenBack: (look: () => void) => void) => Promise<void>;

interface Page {
  title: HTMLElement;
  content: HTMLElement;
  /** Its controls that follow the stored settings. */
  draws: Draw[];
  look: () => void;
}

/** Whether a text box or key field holds something other than what the page put there. */
const hasUnsavedText = ({ content }: Page): boolean =>
  [...content.querySelectorAll<HTMLInputElement>("input[type=text], input[type=password]")].some((box) => box.value !== box.defaultValue);

/** The pages of the Settings window. One with unsaved text is shown again as it is, for as long as the window is open; the others are drawn anew. */
export class OpenPages<Id> {
  private readonly pages = new Map<Id, Page>();

  constructor(private readonly body: HTMLElement, private readonly stored: StoredSettings) {}

  /** Shows the page as the person left it; false when it has no unsaved text and is to be drawn. */
  back(id: Id): boolean {
    const page = this.unsaved(id);
    if (page === null) return false;
    this.showAgain(page);
    return true;
  }

  /** Draws the page and shows it, unless the person typed into its earlier drawing meanwhile. */
  async draw(id: Id, title: string, fill: Fill): Promise<void> {
    const replaced = this.unsaved(id);
    const page: Page = { title: el("h1", {}, [title]), content: el("div", { class: "pane-body" }), draws: [], look: () => {} };
    const shown = this.stored.startPage();
    await fill(page.content, (look) => (page.look = look));
    const typed = this.unsaved(id);
    if (typed !== null && typed !== replaced) return this.showAgain(typed);
    this.pages.set(id, page);
    this.body.replaceChildren(page.title, page.content);
    page.draws = shown(this.unsavedDraws());
  }

  private showAgain(page: Page): void {
    // Put in again, a box would lose its cursor.
    if (!page.content.isConnected) this.body.replaceChildren(page.title, page.content);
    this.stored.startPage()(this.unsavedDraws());
    page.look();
  }

  private unsaved(id: Id): Page | null {
    const page = this.pages.get(id);
    return page !== undefined && hasUnsavedText(page) ? page : null;
  }

  /** The controls that go on following the stored settings while another page is shown. */
  private unsavedDraws(): Draw[] {
    return [...this.pages.values()].filter(hasUnsavedText).flatMap(({ draws }) => draws);
  }
}
