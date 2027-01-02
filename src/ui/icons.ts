/** Button icons as SVG paths on a 12 px grid, so they sit centred where a font character would sit on its baseline. */
export type IconName = "expand" | "collapse" | "dismiss" | "mic" | "wave" | "sound" | "muted" | "pause" | "micOff" | "history" | "settings" | "stop" | "resume" | "retry" | "send" | "act" | "background" | "dry" | "guide" | "shield" | "check";

const PATHS: Record<IconName, string> = {
  expand: "M2.5 4.5 6 8l3.5-3.5",
  collapse: "M2.5 7.5 6 4l3.5 3.5",
  dismiss: "M3 3l6 6M9 3 3 9",
  mic: "M6 1.5c.83 0 1.5.67 1.5 1.5v2.8a1.5 1.5 0 0 1-3 0V3c0-.83.67-1.5 1.5-1.5ZM2.8 5.8a3.2 3.2 0 0 0 6.4 0M6 9v1.6",
  wave: "M1.5 4.8v2.4M3.75 3v6M6 1.5v9M8.25 3v6M10.5 4.8v2.4",
  sound: "M1.5 4.6h1.7L6 2.3v7.4L3.2 7.4H1.5ZM7.8 4.4a2.3 2.3 0 0 1 0 3.2M9.3 2.9a4.4 4.4 0 0 1 0 6.2",
  pause: "M4.2 3v6M7.8 3v6",
  stop: "M3 3h6v6H3Z",
  resume: "M4 2.5 9.3 6 4 9.5Z",
  send: "M6 10V2.2M2.8 5.3 6 2.1l3.2 3.2",
  act: "M2.4 1.7 10.2 5.4 6.8 6.7 5.4 10.1Z",
  background: "M1.6 4.6h6v5.2h-6ZM4.2 4.6V2.1h6.2v5.2H7.6",
  dry: "M1.6 3.1l.9.9 1.7-1.8M6.2 3.2h4.2M1.6 8.2l.9.9 1.7-1.8M6.2 8.4h4.2",
  guide: "M6 1.5a4.5 4.5 0 1 0 0 9 4.5 4.5 0 0 0 0-9ZM6 5.1a.9.9 0 1 0 0 1.8.9.9 0 0 0 0-1.8Z",
  retry: "M9.9 4.4A4.3 4.3 0 1 0 10.3 6.6M10.2 2v2.6H7.6",
  micOff: "M7.5 6V3a1.5 1.5 0 0 0-2.9-.5M4.5 5v.8a1.5 1.5 0 0 0 2.3 1.3M2.8 5.8a3.2 3.2 0 0 0 5.4 2.3M6 9v1.6M2 1.8l8 8.4",
  history: "M2.1 4.2A4.3 4.3 0 1 1 1.7 6.6M1.8 2.2v2.2H4M6 3.8V6l1.6 1",
  settings: "M1.5 3.5h5M9.5 3.5h1M1.5 8.5h1M5.5 8.5h5M9.5 3.5a1.5 1.5 0 1 1-3 0 1.5 1.5 0 0 1 3 0ZM5.5 8.5a1.5 1.5 0 1 1-3 0 1.5 1.5 0 0 1 3 0Z",
  muted: "M1.5 4.6h1.7L6 2.3v7.4L3.2 7.4H1.5ZM8 4.6l2.8 2.8M10.8 4.6 8 7.4",
  shield: "M6 1.4 9.7 2.7v3.1c0 2.1-1.4 3.7-3.7 4.8-2.3-1.1-3.7-2.7-3.7-4.8V2.7Z",
  check: "M2.3 6.2 4.9 8.8 9.7 3.6",
};

const SVG = "http://www.w3.org/2000/svg";

export function icon(name: IconName): SVGSVGElement {
  const svg = document.createElementNS(SVG, "svg");
  svg.setAttribute("viewBox", "0 0 12 12");
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("class", "glyph");
  const path = document.createElementNS(SVG, "path");
  path.setAttribute("d", PATHS[name]);
  svg.append(path);
  return svg;
}
