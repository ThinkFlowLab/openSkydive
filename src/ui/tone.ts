const CHIRPS = 30; // two seconds apart: one minute
const BEEPS = [0, 0.25]; // when each beep of a chirp begins, in seconds

/** The sound of a timer or an alarm, made here: no file, and nothing to download. */
export class Tone {
  private audio: AudioContext | null = null;

  constructor(private readonly open: () => AudioContext = () => new AudioContext()) {}

  /** The whole of it is given to the audio clock at once: a page's own timers are slowed down in a window behind others. */
  play(repeats: boolean): void {
    this.stop();
    const audio = this.open();
    this.audio = audio;
    const begin = audio.currentTime + 0.05;
    for (let chirp = 0; chirp < (repeats ? CHIRPS : 1); chirp++) for (const beep of BEEPS) this.beep(audio, begin + chirp * 2 + beep);
  }

  stop(): void {
    void this.audio?.close();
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
