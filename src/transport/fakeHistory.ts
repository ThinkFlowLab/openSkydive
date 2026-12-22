import type { HistoryItem } from "../settings/api";

const MINUTE = 60_000;

const TASKS: (Omit<HistoryItem, "atMs"> & { minutesAgo: number })[] = [
  { minutesAgo: 5, request: "Rename the screenshots on my Desktop by date and move them into a folder called Screenshots 2026", mode: "act", outcome: "done", summary: "Renamed 14 files and moved them to Desktop/Screenshots 2026.", steps: 9, durationMs: 72_000 },
  { minutesAgo: 1_440, request: "Find the cheapest direct train to Basel on Friday after 16:00 and put it in my calendar without inviting anyone", mode: "background", outcome: "done", summary: "Added “Train to Basel, 16:34” to Friday. No one was invited.", steps: 12, durationMs: 125_000 },
  { minutesAgo: 1_500, request: "Fill in the expense form with the four receipts in Downloads", mode: "act", outcome: "failed", summary: "The form rejected the date 31/11/2026. Two receipts are saved.", steps: 7, durationMs: 58_000 },
  { minutesAgo: 12_960, request: "Show me how to turn on Focus for one hour", mode: "guide", outcome: "stopped", summary: "", steps: 3, durationMs: 24_000 },
];

/** Finished tasks for the browser preview, which has no app to read them from. */
export const fakeHistory = (now: number): HistoryItem[] =>
  TASKS.map(({ minutesAgo, ...task }) => ({ ...task, atMs: now - minutesAgo * MINUTE }));
