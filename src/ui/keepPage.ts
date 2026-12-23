/** F5 and Ctrl+R or ⌘R, with Shift too, by the letter or by its place on the keyboard. Alt makes it a character. */
const reloads = ({ key, code, ctrlKey, metaKey, altKey }: KeyboardEvent): boolean =>
  key === "F5" || key === "BrowserRefresh" || ((ctrlKey || metaKey) && !altKey && (key.toLowerCase() === "r" || code === "KeyR"));

/** Whether the menu is about text there: in a box, or selected under the pointer. Such a menu has Copy or Paste and no Reload. */
function offersText({ target, clientX: x, clientY: y }: MouseEvent): boolean {
  if (target instanceof Element && target.closest("input, textarea") !== null) return true;
  const selection = getSelection();
  if (selection === null || selection.isCollapsed) return false;
  return [...selection.getRangeAt(0).getClientRects()].some((box) => x >= box.left && x <= box.right && y >= box.top && y <= box.bottom);
}

/** Keeps the person from loading a page again by accident: it would lose the task or the half-filled form it shows. */
export function keepPage(page: Window): void {
  page.addEventListener("keydown", (event) => {
    if (reloads(event)) event.preventDefault();
  });
  page.addEventListener("contextmenu", (event) => {
    if (!offersText(event)) event.preventDefault();
  });
}
