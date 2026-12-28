const CHIRPS = 30; // two seconds apart: one minute
const BEEPS = [0, 0.25]; // when each beep of a chirp begins, in seconds

export class Tone {
  private audio: AudioContext | null = null;

  constructor(private readonly open: () => AudioContext = () => new AudioContext()) {}

  // A background webview may throttle JS timers. Schedule each beep on the audio clock.
  async play(repeats: boolean): Promise<void> {
    this.stop();
    const audio = this.open();
    this.audio = audio;
    try {
      if (audio.state === "suspended") await audio.resume();
      if (audio !== this.audio) return;
      const begin = audio.currentTime + 0.05;
      for (let chirp = 0; chirp < (repeats ? CHIRPS : 1); chirp++) {
        for (const beep of BEEPS) this.beep(audio, begin + chirp * 2 + beep);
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
  }

  private beep(audio: AudioContext, at: number): void {
    const [source, loudness] = [audio.createOscillator(), audio.createGain()];
    source.frequency.value = 880;
    // A slope at each end: a sudden start or stop clicks.
    loudness.gain.setValueAtTime(0, at);
    loudness.gain.linearRampToValueAtTime(0.4, at + 0.02);
    loudness.gain.setValueAtTime(0.4, at + 0.14);
    loudness.gain.linearRampToValueAtTime(0, at + 0.18);
    source.connect(loudness).connect(audio.destination);
    source.start(at);
    source.stop(at + 0.2);
  }
}
