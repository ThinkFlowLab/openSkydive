import type { Draw } from "./storedSettings";

/** A page of the Settings window as it was drawn. */
export interface Page {
  title: HTMLElement;
  content: HTMLElement;
  /** Its controls that follow the stored settings. */
  draws: Draw[];
  /** Looks again at what the page read outside the stored settings, and leaves the typed text. */
  again: () => void;
}

/** Text boxes and key fields that hold something other than what the page put there. */
const hasUnsavedText = ({ content }: Page): boolean =>
  [...content.querySelectorAll<HTMLInputElement>("input[type=text], input[type=password]")].some((box) => box.value !== box.defaultValue);

/** The pages drawn so far. One with unsaved text is shown again as it is, for as long as the window is open. */
export class OpenPages<Id> {
  private readonly pages = new Map<Id, Page>();

  set(id: Id, page: Page): void {
    this.pages.set(id, page);
  }

  unsaved(id: Id): Page | null {
    const page = this.pages.get(id);
    return page !== undefined && hasUnsavedText(page) ? page : null;
  }

  /** The controls that go on following the stored settings while another page is shown. */
  unsavedDraws(): Draw[] {
    return [...this.pages.values()].filter(hasUnsavedText).flatMap(({ draws }) => draws);
  }
}
