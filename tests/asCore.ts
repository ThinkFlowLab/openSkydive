import { fill } from "../src/i18n";
import english from "../src/i18n/en.json";
import { englishOf, type Said } from "../src/core/said";

/** Every text of a group of en.json with its code; of one text, that one. */
export function sentencesOf(group: string): [code: string, text: string][] {
  const under = (node: object, path: string): [string, string][] =>
    Object.entries(node).flatMap(([key, text]: [string, string | object]) =>
      typeof text === "string" ? [[`${path}.${key}`, text] as [string, string]] : under(text, `${path}.${key}`));
  const node = group.split(".").reduce<object>((node, key) => (node as Record<string, object>)[key]!, english) as object | string;
  return typeof node === "string" ? [[group, node]] : under(node, group);
}
const SENTENCES = new Map(Object.keys(english).flatMap(sentencesOf));

/** The core's own sentence as it sends it (`said!` in src-tauri/src/said.rs). */
export function asCore(code: string, values: Record<string, Said> = {}): Said {
  const text = SENTENCES.get(code);
  if (text === undefined) throw new Error(`en.json has no ${code}`);
  return { text: fill(text, Object.fromEntries(Object.entries(values).map(([name, value]) => [name, englishOf(value)]))), say: { code, values } };
}
