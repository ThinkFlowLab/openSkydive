// Which voice the panel's microphone starts, read from the settings and from what is set up on this computer.
import { DICTATION, type OverlayState, type Talk } from "../core/overlayState";
import type { Settings } from "../settings/api";
import type { VoiceModels, VoiceSetupApi, VoiceSource } from "./voiceChecklist";

type Reads = Pick<VoiceSetupApi, "chosen" | "key" | "models">;
type Picked = Pick<Settings, "voiceSource" | "voiceOn">;

/** GPT-Live needs none of these: `scripts/start.sh --gpt-live` gets what it uses. */
const hasModels = async (setup: Reads, source: VoiceSource): Promise<boolean> => {
  if (source === "gpt-live") return true;
  const { missingBytes, problem } = await setup.models();
  return missingBytes === 0 && problem === null;
};

/** Whether the voice has its key and models; `demo` where no cloud voice runs. */
async function readiness(setup: Reads, source: VoiceSource): Promise<"ready" | "unset" | "demo" | "unknown"> {
  try {
    const key = await setup.key(source, false);
    if (key.demo) return "demo";
    return key.state === "ready" && (await hasModels(setup, source)) ? "ready" : "unset";
  } catch {
    return "unknown";
  }
}

/** Whether the person left this voice to start with the bar. GPT-Live asks each time. */
const leftOn = (source: VoiceSource, { voiceOn }: Picked): boolean => source !== "gpt-live" && (voiceOn ?? source === "gemini");

/** `startsHere`: whether a cloud voice can start with the bar on this system. */
export async function readTalk(setup: Reads, now: Picked, startsHere: boolean): Promise<Talk> {
  const source = await setup.chosen();
  if (source === "dictation") return DICTATION;
  const found = await readiness(setup, source);
  // Where their keys chose Gemini for them, they keep dictation until it works, or silence once they turned it off.
  if (found === "demo" || (found !== "ready" && now.voiceSource === null && now.voiceOn !== false)) return DICTATION;
  const ready = found !== "unset"; // not known, the bridge says what is missing
  return { source, ready, startsWithBar: ready && startsHere && leftOn(source, now) };
}

/** Keeps the bar's `Talk` true: read at the start, after each saved setting, once models are there, and as the bar opens without them. */
export class TalkReader {
  private reads = 0;
  private closed = true;

  private models: VoiceModels | null = null;
  private readonly setup: Reads;

  constructor(setup: Reads & Pick<VoiceSetupApi, "watchDownload">, private now: Picked, private readonly startsHere: boolean, private readonly tell: (talk: Talk) => void) {
    this.setup = { chosen: setup.chosen, key: setup.key, models: async () => (this.models === null ? this.look(setup) : this.models) };
    setup.watchDownload((at) => at === null && this.read());
    this.read();
  }

  settings(now: Picked): void {
    this.now = now;
    this.read();
  }

  /** As the bar opens, a voice that lacked something is looked at again: it may be there now. */
  drawn({ phase, talk }: OverlayState): void {
    if (this.closed && phase !== "idle" && !talk.ready) this.read();
    this.closed = phase === "idle";
  }

  /** Looking for the models starts the bridge's Python, so it ends once they are there. */
  private async look(setup: Reads): Promise<VoiceModels> {
    const found = await setup.models();
    if (found.missingBytes === 0 && found.problem === null) this.models = found;
    return found;
  }

  /** Only the last answer counts: a slow one may tell of a voice picked before. */
  private read(): void {
    const turn = ++this.reads;
    readTalk(this.setup, this.now, this.startsHere).then(
      (talk) => turn === this.reads && this.tell(talk),
      (error: unknown) => {
        console.error("openSkydive: could not read the picked voice", error);
        if (turn === this.reads) this.tell(DICTATION);
      },
    );
  }
}
