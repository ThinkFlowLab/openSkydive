/** Button icons as SVG paths on a 12 px grid, so they sit centred where a font character would sit on its baseline. */
export type IconName = "expand" | "collapse" | "dismiss" | "mic" | "wave" | "sound" | "muted" | "loop" | "pause" | "micOff" | "history" | "settings" | "stop" | "resume" | "retry";

const PATHS: Record<IconName, string> = {
  expand: "M2.5 4.5 6 8l3.5-3.5",
  collapse: "M2.5 7.5 6 4l3.5 3.5",
  dismiss: "M3 3l6 6M9 3 3 9",
  mic: "M6 1.5c.83 0 1.5.67 1.5 1.5v2.8a1.5 1.5 0 0 1-3 0V3c0-.83.67-1.5 1.5-1.5ZM2.8 5.8a3.2 3.2 0 0 0 6.4 0M6 9v1.6",
  wave: "M1.5 4.8v2.4M3.75 3v6M6 1.5v9M8.25 3v6M10.5 4.8v2.4",
  sound: "M1.5 4.6h1.7L6 2.3v7.4L3.2 7.4H1.5ZM7.8 4.4a2.3 2.3 0 0 1 0 3.2M9.3 2.9a4.4 4.4 0 0 1 0 6.2",
  loop: "M2 5.5V5a2 2 0 0 1 2-2h5.5M8 1.3 9.7 3 8 4.7M10 6.5V7a2 2 0 0 1-2 2H2.5M4 7.3 2.3 9 4 10.7",
  pause: "M4.2 3v6M7.8 3v6",
  stop: "M3 3h6v6H3Z",
  resume: "M4 2.5 9.3 6 4 9.5Z",
  retry: "M9.9 4.4A4.3 4.3 0 1 0 10.3 6.6M10.2 2v2.6H7.6",
  micOff: "M7.5 6V3a1.5 1.5 0 0 0-2.9-.5M4.5 5v.8a1.5 1.5 0 0 0 2.3 1.3M2.8 5.8a3.2 3.2 0 0 0 5.4 2.3M6 9v1.6M2 1.8l8 8.4",
  history: "M2.1 4.2A4.3 4.3 0 1 1 1.7 6.6M1.8 2.2v2.2H4M6 3.8V6l1.6 1",
  settings: "M1.5 3.5h5M9.5 3.5h1M1.5 8.5h1M5.5 8.5h5M9.5 3.5a1.5 1.5 0 1 1-3 0 1.5 1.5 0 0 1 3 0ZM5.5 8.5a1.5 1.5 0 1 1-3 0 1.5 1.5 0 0 1 3 0Z",
  muted: "M1.5 4.6h1.7L6 2.3v7.4L3.2 7.4H1.5ZM8 4.6l2.8 2.8M10.8 4.6 8 7.4",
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
