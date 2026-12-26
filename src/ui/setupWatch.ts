// Keeps the bar's notice about missing setup true.
import { showsSetupGaps, type OverlayState, type SetupGaps } from "../core/overlayState";
import type { PermissionsApi } from "../welcome/permissionsPage";

/** How often macOS is asked while the bar says that a permission is missing. It tells nobody when one is granted. */
const CHECK_MS = 2000;

interface Reads extends Pick<PermissionsApi, "permissions"> {
  /** All that is missing; null where the core does not know. Reads the keychain, so it is not repeated on a timer. */
  gaps(): Promise<SetupGaps | null>;
}

/** Reads what is missing at the start, after each saved setting and as the box opens, and the permissions while their notice shows. */
export class SetupWatch {
  private reads = 0;
  private lastPhase: OverlayState["phase"] = "idle";
  /** What the notice in view says is missing; null while no missing permission is in view. */
  private inView: SetupGaps | null = null;
  private waiting = false;

  constructor(private readonly setup: Reads, private readonly tell: (gaps: SetupGaps) => void) {
    this.read();
  }

  read(): void {
    const turn = ++this.reads;
    this.setup.gaps().then(
      (gaps) => void (turn === this.reads && gaps !== null && this.tell(gaps)),
      (error: unknown) => console.error("openSkydive: could not read what setup lacks", error),
    );
  }

  drawn(state: OverlayState): void {
    if (state.phase === "prompt" && this.lastPhase !== "prompt") this.read();
    this.lastPhase = state.phase;
    const { accessibility, screen } = state.setupGaps;
    this.inView = state.view === "panel" && showsSetupGaps(state) && (accessibility || screen) ? state.setupGaps : null;
    this.checkLater();
  }

  private checkLater(): void {
    if (this.inView === null || this.waiting) return;
    this.waiting = true;
    setTimeout(() => void this.check(), CHECK_MS);
  }

  /** One check at a time. One that fails is made again; one that a newer reading overtook does not count. */
  private async check(): Promise<void> {
    const turn = this.reads;
    const now = this.inView === null ? null : await this.setup.permissions().catch(() => null);
    this.waiting = false;
    const said = this.inView;
    if (now !== null && said !== null && turn === this.reads && (said.accessibility === now.accessibility || said.screen === now.screen)) {
      this.tell({ ...said, accessibility: !now.accessibility, screen: !now.screen });
    }
    this.checkLater();
  }
}
