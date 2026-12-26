/** A second look at the microphone, for the time in which the recognizer is not connected. */
export interface SoundWatch {
  /** When it first heard sound, or null. */
  firstSound(): number | null;
  stop(): void;
}

/** -40 dBFS. ponytail: one fixed level, measure the room's own as `Level` in src-tauri/src/voice/mod.rs does if noise holds requests. */
const LOUD = 0.01;
const LOOK_MS = 40;
/** Sound this soon after the microphone opened probably began before it. */
const BEGAN_BEFORE_MS = 300;

/** Watches the microphone for sound. While it cannot be watched, that counts as sound: nobody knows what was missed. */
export function watchSound(): SoundWatch {
  const asked = Date.now();
  let watchedFrom: number | null = null;
  let first: number | null = null;
  let stopped = false;
  let release = (): void => {};
  const look = async (): Promise<void> => {
    const microphone = await navigator.mediaDevices.getUserMedia({ audio: true });
    release = () => {
      for (const track of microphone.getTracks()) track.stop();
    };
    if (stopped) return release();
    const audio = new AudioContext();
    const meter = audio.createAnalyser();
    audio.createMediaStreamSource(microphone).connect(meter);
    const block = new Float32Array(meter.fftSize);
    const timer = setInterval(() => {
      if (audio.currentTime === 0) return;
      const now = Date.now();
      watchedFrom ??= now;
      meter.getFloatTimeDomainData(block);
      const level = Math.sqrt(block.reduce((sum, sample) => sum + sample * sample, 0) / block.length);
      if (level > LOUD) first ??= now - watchedFrom < BEGAN_BEFORE_MS ? asked : now;
    }, LOOK_MS);
    const letGo = release;
    release = () => {
      clearInterval(timer);
      letGo();
      void audio.close();
    };
  };
  look().catch((error: unknown) => console.warn(`openSkydive: could not watch the microphone: ${String(error)}`));
  return {
    firstSound: () => (watchedFrom === null ? asked : first),
    stop: () => {
      stopped = true;
      release();
    },
  };
}

/** WebView2's speech service reset 3 of 4 connections, each within 0.5 s of the start (189 tries, 2026-12-25); a later refusal counts as a lost connection. */
const THROUGH_MS = 700;
const MOST_REFUSALS = 20;

/** The connection of WebView2's recognizer to its speech service: the page is told only that a run failed, or nothing. */
export class SpeechConnection {
  private refusals = 0;
  private through = false;
  private opened = 0;
  private timer: ReturnType<typeof setTimeout> | undefined;
  private sound: SoundWatch | null = null;

  /** `connected` hears that the service took it, and whether there was sound before that. */
  constructor(
    private readonly watch: () => SoundWatch,
    private readonly connected: (missed: boolean) => void,
  ) {}

  /** A run began. */
  opens(): void {
    this.opened = Date.now();
    this.sound ??= this.watch();
    clearTimeout(this.timer);
    this.timer = setTimeout(() => this.isThrough(), THROUGH_MS);
  }

  isThrough(): void {
    if (this.through) return;
    const first = this.sound?.firstSound() ?? null;
    this.close();
    this.through = true;
    this.connected(first !== null && first < this.opened);
  }

  /** A run ended: whether the service refused it, and whether to try again at once. */
  ends(error: string): "refused" | "given up" | null {
    clearTimeout(this.timer);
    if (this.through || error !== "network") {
      this.through = false;
      this.sound ??= this.watch();
      return null;
    }
    this.refusals++;
    return this.refusals < MOST_REFUSALS ? "refused" : "given up";
  }

  /** Forgets the connection: the next start begins anew. */
  close(): void {
    [this.through, this.refusals] = [false, 0];
    clearTimeout(this.timer);
    this.sound?.stop();
    this.sound = null;
  }
}
