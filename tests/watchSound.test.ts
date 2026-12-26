import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { watchSound } from "../src/ui/speechConnection";

/** The microphone as the page gets it: its level, whether the audio engine runs, and what was let go. */
let level: number;
let engineTime: number;
let letGo: string[];
let grants: () => Promise<unknown>;
let asks: unknown[];

beforeEach(() => {
  vi.useFakeTimers();
  [level, engineTime, letGo, asks] = [0, 1, [], []];
  grants = () => Promise.resolve({ getTracks: () => [{ stop: () => void letGo.push("microphone") }] });
  vi.stubGlobal("navigator", { mediaDevices: { getUserMedia: (what: unknown) => (asks.push(what), grants()) } });
  vi.stubGlobal("AudioContext", class {
    get currentTime(): number { return engineTime; }
    createAnalyser = () => ({ fftSize: 8, getFloatTimeDomainData: (block: Float32Array) => void block.fill(level) });
    createMediaStreamSource = () => ({ connect: () => {} });
    close = () => Promise.resolve(void letGo.push("engine"));
  });
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

const after = (ms: number): Promise<unknown> => vi.advanceTimersByTimeAsync(ms);

it("tells when the first sound came, not a later one, and hears none in a quiet room", async () => {
  const watch = watchSound();
  level = 0.005;
  await after(400);
  expect(watch.firstSound()).toBeNull();
  level = 0.05;
  await after(40);
  const first = watch.firstSound();
  expect(first).toBeGreaterThan(Date.now() - 80);
  await after(400);
  expect(watch.firstSound()).toBe(first);
});

it("counts the time before it can watch as sound", async () => {
  const asked = Date.now();
  const watch = watchSound();
  expect(watch.firstSound()).toBe(asked);
  await after(40);
  expect(watch.firstSound()).toBeNull();
});

it("counts sound right after the microphone opened as begun before it", async () => {
  const asked = Date.now();
  const watch = watchSound();
  await after(200);
  level = 0.05;
  await after(80);
  expect(watch.firstSound()).toBe(asked);
});

it("lets the microphone go when the audio engine cannot be made", async () => {
  vi.stubGlobal("AudioContext", class { constructor() { throw new Error("no engine"); } });
  const asked = Date.now();
  const watch = watchSound();
  await after(100);
  watch.stop();
  expect([letGo, watch.firstSound()]).toEqual([["microphone"], asked]);
  watchSound().stop();
  await after(0);
  expect(letGo).toEqual(["microphone", "microphone"]);
});

it("asks for the microphone alone, and gives a slow audio engine time to start", async () => {
  engineTime = 0;
  const watch = watchSound();
  await after(500);
  engineTime = 0.1;
  await after(1000);
  expect([asks, watch.firstSound()]).toEqual([[{ audio: true }], null]);
});

it.each([
  ["the microphone is refused", () => void (grants = () => Promise.reject(new Error("NotAllowedError")))],
  ["the audio engine never runs", () => void (engineTime = 0)],
])("counts as sound when %s", async (_, breaks) => {
  breaks();
  const asked = Date.now();
  const watch = watchSound();
  await after(1100);
  expect(watch.firstSound()).toBe(asked);
});

it("lets the microphone go, also when it was stopped before it had one", async () => {
  const watch = watchSound();
  await after(0);
  watch.stop();
  expect(letGo).toEqual(["microphone", "engine"]);
  watchSound().stop();
  await after(0);
  expect(letGo).toEqual(["microphone", "engine", "microphone"]);
});
