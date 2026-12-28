const CHIRPS = 30; // two seconds apart: one minute
const BEEPS = [0, 0.25]; // when each beep of a chirp begins, in seconds

// A webview can leave resume pending until a user gesture that the alarm window never receives.
async function resume(audio: AudioContext): Promise<void> {
  let timer: number | undefined;
  const deadline = new Promise<never>((_, reject) => {
    timer = window.setTimeout(() => reject(new Error("Alarm playback did not start")), 2000);
  });
  try {
    await Promise.race([audio.resume(), deadline]);
  } finally {
    window.clearTimeout(timer);
  }
}

export class Tone {
  private audio: AudioContext | null = null;

  private repeatUntil = 0;
  private repeatRequested = false;

  finishRepeats(): void {
    this.repeatRequested = false;
    if (this.repeatUntil) this.stop();
  }

  repeating(): boolean {
    if (this.audio && this.repeatRequested && !this.repeatUntil) return true;
    return this.audio?.state === "running" && this.audio.currentTime < this.repeatUntil;
  }

  constructor(private readonly open: () => AudioContext = () => new AudioContext()) {}

  // A background webview may throttle JS timers. Schedule each beep on the audio clock.
  async play(repeats: boolean): Promise<void> {
    this.stop();
    const audio = this.open();
    this.audio = audio;
    this.repeatRequested = repeats;
    try {
      if (audio.state === "suspended") await resume(audio);
      if (audio !== this.audio) return;
      const begin = audio.currentTime + 0.05;
      for (let chirp = 0; chirp < (this.repeatRequested ? CHIRPS : 1); chirp++) {
        for (const beep of BEEPS) {
          const end = this.beep(audio, begin + chirp * 2 + beep);
          if (this.repeatRequested) this.repeatUntil = end;
        }
      }
    } catch (error) {
      if (audio !== this.audio) return;
      this.stop();
      throw error;
    }
  }

  stop(): void {
    const audio = this.audio;
    if (audio && audio.state !== "closed") void audio.close();
    this.audio = null;
    this.repeatUntil = 0;
  }

  private beep(audio: AudioContext, at: number): number {
    const [source, loudness] = [audio.createOscillator(), audio.createGain()];
    source.frequency.value = 880;
    // A slope at each end: a sudden start or stop clicks.
    loudness.gain.setValueAtTime(0, at);
    loudness.gain.linearRampToValueAtTime(0.4, at + 0.02);
    loudness.gain.setValueAtTime(0.4, at + 0.14);
    loudness.gain.linearRampToValueAtTime(0, at + 0.18);
    source.connect(loudness).connect(audio.destination);
    source.start(at);
    const end = at + 0.2;
    source.stop(end);
    return end;
  }
}
