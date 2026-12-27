import type { ChatGPTApi, PlanModel, PlanStatus } from "../src/settings/chatgptSignIn";

/** The core's side of the ChatGPT sign-in. */
export class FakeChatGPT implements ChatGPTApi {
  readonly signedIn: PlanStatus = { signedIn: true, plan: true, email: "ada@example.com", known: true, waiting: false };
  now: PlanStatus = { signedIn: false, plan: null, email: null, known: false, waiting: false };
  offered: PlanModel[] | Error = [{ id: "gpt-9-large", name: "GPT-9 Large" }, { id: "gpt-6.1-terra", name: "GPT-6.1 Terra" }];
  confirms = true;
  fails: Error | null = null;
  unreadable: Error | null = null;
  /** The browser is open, and nobody has finished there. */
  waits = false;
  calls: string[] = [];
  private end: (kept: boolean) => void = () => {};
  private heard = (): void => {};
  watch = (heard: () => void): void => void (this.heard = heard);
  /** What another window, or the person in the browser, did. */
  becomes(now: Partial<PlanStatus>): void {
    this.now = { ...this.now, ...now };
    this.heard();
  }
  finish = (): void => (this.becomes(this.signedIn), this.end(true));
  status = async (again: boolean): Promise<PlanStatus> => {
    if (again) this.calls.push("read again");
    if (this.unreadable !== null) throw this.unreadable;
    return this.now;
  };
  signIn = async (another: boolean): Promise<boolean> => {
    this.calls.push(another ? "sign in as another" : "sign in");
    if (this.fails !== null) throw this.fails;
    if (this.waits) {
      this.becomes({ waiting: true });
      return new Promise((resolve) => (this.end = resolve));
    }
    this.becomes(this.signedIn);
    return true;
  };
  cancel = async (): Promise<void> => {
    this.calls.push("cancel");
    this.becomes({ waiting: false });
    this.end(false);
  };
  /** OpenAI's answer to a sign-out, when a test lets it wait. */
  answers: Promise<void> = Promise.resolve();
  signOut = async (): Promise<boolean> => {
    this.calls.push("sign out");
    await this.answers;
    this.becomes({ signedIn: false, plan: null, email: null });
    return this.confirms;
  };
  models = async (): Promise<PlanModel[]> => {
    if (this.offered instanceof Error) throw this.offered;
    return this.offered;
  };
  openUsage = async (): Promise<void> => void this.calls.push("usage");
}
