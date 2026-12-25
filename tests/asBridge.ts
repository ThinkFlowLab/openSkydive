import messages from "../bridge/openskydive_bridge/messages.json";
import type { AgentEvent, Say } from "../src/core/protocol";

/** Every sentence of the bridge that takes no value, with its code. */
function sentences(node: object, path = ""): [string, string][] {
  return Object.entries(node).flatMap(([key, text]: [string, string | object]) =>
    typeof text === "string" ? [[text, path + key] as [string, string]] : sentences(text, `${path}${key}.`));
}
const CODES = new Map(sentences(messages));

/** The event as the bridge sends it: its own sentences come with their codes (`says` in messages.py). */
export function asBridge<Sent extends AgentEvent>(event: Sent): Sent {
  const say = Object.entries(event).flatMap(([field, text]): [string, Say][] => {
    const code = typeof text === "string" ? CODES.get(text) : undefined;
    return code === undefined ? [] : [[field, { code, values: {} }]];
  });
  return say.length === 0 ? event : { ...event, say: Object.fromEntries(say) };
}
