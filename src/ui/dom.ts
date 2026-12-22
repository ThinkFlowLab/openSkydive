/** Builds an element. Children given as strings become text, never markup. */
export function el<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  attrs: Record<string, string> = {},
  children: (Node | string)[] = [],
): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(attrs)) node.setAttribute(name, value);
  node.append(...children);
  return node;
}

// ---- small helpers that touch the page only when something really changed ----------------
// Each write to the page, even of the same value, is work for the browser and a chance to
// flicker, so every update below compares first.

export function setText(node: Element, text: string): void {
  if (node.textContent !== text) node.textContent = text;
}

export function setAttr(node: Element, name: string, value: string | null): void {
  if (node.getAttribute(name) === value) return;
  if (value === null) node.removeAttribute(name);
  else node.setAttribute(name, value);
}

export function setShown(node: HTMLElement, shown: boolean): void {
  if (node.hidden === !shown) return;
  node.hidden = !shown;
}
