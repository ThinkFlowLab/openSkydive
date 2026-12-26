// @vitest-environment jsdom
import { beforeEach, describe, expect, it } from "vitest";
import { CoreError } from "../src/core/said";
import { ChatGPTSignIn, type PlanModel } from "../src/settings/chatgptSignIn";
import { FakeChatGPT } from "./fakeChatGPT";

const flush = async (): Promise<void> => {
  for (let i = 0; i < 6; i++) await new Promise((resolve) => setTimeout(resolve, 0));
};
let plan: FakeChatGPT;
let panel: ChatGPTSignIn;
/** What the settings say about the tasks. */
let tasks: { saved: boolean; live: string | null };
let changes: number;
let offered: PlanModel[] | null;

const open = async (): Promise<void> => {
  panel.open();
  await flush();
};
const said = (): string => panel.node.textContent ?? "";
const error = (): string => panel.node.querySelector("[role=alert]")?.textContent ?? "";
const buttons = (): string[] => [...panel.node.querySelectorAll("button")].map((each) => each.textContent ?? "");
const press = async (name: string): Promise<void> => {
  [...panel.node.querySelectorAll("button")].find((each) => each.textContent === name)!.click();
  await flush();
};
const signedOut = { signedIn: false, plan: null, email: null };

beforeEach(() => {
  plan = new FakeChatGPT();
  [tasks, changes, offered] = [{ saved: true, live: null }, 0, null];
  panel = new ChatGPTSignIn(plan, { locale: "en", saveLabel: "Save", tasks: () => tasks, changed: () => (changes += 1), offered: (models) => (offered = models), drawn: () => {} });
  document.body.replaceChildren(panel.node);
});

describe("the ChatGPT sign-in", () => {
  it("waits for the browser, and goes back when it is cancelled", async () => {
    plan.waits = true;
    await open();
    await press("Continue with ChatGPT");
    expect([said().includes("Finish signing in in your browser."), buttons(), panel.ready()]).toEqual([true, ["Cancel"], false]);
    await press("Cancel");
    expect([buttons(), error()]).toEqual([["Continue with ChatGPT"], ""]);
  });

  it("shows a sign-in that began before the panel was drawn, and can cancel it", async () => {
    plan.now = { ...plan.now, waiting: true };
    await open();
    expect([said().includes("Finish signing in"), buttons()]).toEqual([true, ["Cancel"]]);
    panel.close();
    expect(plan.calls).toEqual([]); // another window may have begun it
  });

  it("ends the wait at once on Cancel, also while the core still ends a sign-in", async () => {
    plan.waits = true;
    await open();
    await press("Continue with ChatGPT");
    plan.cancel = () => new Promise(() => {});
    await press("Cancel");
    expect([said().includes("Finish signing in"), buttons()]).toEqual([false, ["Continue with ChatGPT"]]);
  });

  it("hears of a sign-in and a sign-out in the other window", async () => {
    await open();
    plan.becomes(plan.signedIn);
    await flush();
    expect([buttons(), offered?.length, panel.ready()]).toEqual([["Manage usage", "Sign out"], 2, true]);
    plan.becomes(signedOut);
    await flush();
    expect([buttons(), changes, panel.ready()]).toEqual([["Continue with ChatGPT", "Use another account"], 2, false]);
  });

  it("tells of a change of the account or of the plan alone, and of nothing else", async () => {
    plan.now = plan.signedIn;
    await open();
    for (const [now, told] of [[{ email: "bob@example.com" }, 2], [{ plan: false }, 3], [{ known: false }, 3]] as const) {
      plan.becomes(now);
      await flush();
      expect(changes).toBe(told);
    }
  });

  it("drops the models that come after a sign-out or for another account", async () => {
    plan.now = plan.signedIn;
    for (const after of [signedOut, { email: "bob@example.com" }]) {
      const waiting: ((models: PlanModel[] | Error) => void)[] = [];
      plan.models = () => new Promise((resolve, reject) => waiting.push((models) => (models instanceof Error ? reject(models) : resolve(models))));
      plan.becomes(plan.signedIn);
      panel.close();
      await open();
      plan.becomes(after);
      await flush();
      waiting[0]!([{ id: "gpt-9-large", name: "GPT-9 Large" }]);
      await flush();
      expect(offered).toBeNull();
      panel.close();
      plan.becomes(plan.signedIn);
      await open();
      plan.becomes(after);
      await flush();
      waiting.at(after === signedOut ? -1 : -2)!(new CoreError("too late"));
      await flush();
      expect(error()).toBe("");
      panel.close();
    }
  });

  it("shows a sign-out under way, and its end also after a look at the usage", async () => {
    plan.now = plan.signedIn;
    let answer = (): void => {};
    plan.answers = new Promise((resolve) => (answer = resolve));
    await open();
    await press("Manage usage");
    expect([offered?.length, plan.calls]).toEqual([2, ["usage"]]);
    await press("Sign out");
    expect([said().includes("Signing out…"), buttons(), panel.ready()]).toEqual([true, [], false]);
    answer();
    await flush();
    expect(buttons()).toEqual(["Continue with ChatGPT", "Use another account"]);
  });

  it("keeps the keyboard in the panel when its buttons change", async () => {
    plan.waits = true;
    plan.answers = new Promise(() => {});
    await open();
    const focused = async (name: string): Promise<string | null | undefined> => {
      [...panel.node.querySelectorAll("button")].find((each) => each.textContent === name)!.focus();
      await press(name);
      return document.activeElement?.textContent;
    };
    expect(await focused("Continue with ChatGPT")).toBe("Cancel");
    expect(await focused("Cancel")).toBe("Continue with ChatGPT");
    plan.becomes(plan.signedIn);
    await flush();
    expect(await focused("Sign out")).toBe("Signing out…");
    (document.activeElement as HTMLElement).blur();
    plan.becomes(plan.signedIn);
    await flush();
    expect(document.activeElement).toBe(document.body);
  });

  it("says why a sign-in failed or the usage page did not open, and offers both again", async () => {
    plan.fails = new CoreError("OpenAI refused the request (http_500).");
    await open();
    await press("Continue with ChatGPT");
    expect([error(), buttons()]).toEqual(["OpenAI refused the request (http_500).", ["Continue with ChatGPT"]]);
    plan.becomes(plan.signedIn);
    await flush();
    expect(error()).toBe("");
    plan.openUsage = async () => { throw new CoreError("Could not open the page."); };
    await press("Manage usage");
    expect([error(), buttons()]).toEqual(["Could not open the page.", ["Got it", "Manage usage", "Sign out"]]);
  });

  it("asks again when plan use was not allowed", async () => {
    plan.now = { ...plan.signedIn, plan: false };
    await open();
    expect(said()).toContain("openSkydive may not use your plan");
    expect([buttons(), offered, panel.ready()]).toEqual([["Continue with ChatGPT", "Sign out"], null, false]);
    await press("Continue with ChatGPT");
    expect([plan.calls, panel.ready()]).toEqual([["sign in"], true]);
  });

  it("signs out, says when OpenAI did not confirm it, and lets another account in", async () => {
    plan.now = plan.signedIn;
    plan.confirms = false;
    await open();
    await press("Sign out");
    expect(said()).toContain("OpenAI did not confirm it");
    plan.fails = new CoreError("no");
    await press("Use another account");
    expect(plan.calls).toEqual(["sign out", "sign in as another"]);
    expect(said()).not.toContain("did not confirm");
  });

  it("keeps the sign-in when the models cannot be read, and drops that error with the sign-in", async () => {
    plan.now = plan.signedIn;
    plan.offered = new CoreError("Usage limit reached.");
    await open();
    expect([error(), buttons()]).toEqual(["Could not read the models of your plan: Usage limit reached.", ["Manage usage", "Sign out"]]);
    plan.becomes(signedOut);
    await flush();
    expect(error()).toBe("");
  });

  it("offers to try again when the keychain cannot be read, and asks the person anew only then", async () => {
    plan.unreadable = new CoreError("macOS did not allow it");
    await open();
    plan.becomes({});
    await flush();
    expect([error(), buttons(), plan.calls]).toEqual(["macOS did not allow it", ["Try again"], []]);
    await press("Try again");
    expect([error(), buttons(), plan.calls]).toEqual(["macOS did not allow it", ["Try again"], ["read again"]]);
    plan.unreadable = null;
    await press("Try again");
    expect([error(), buttons()]).toEqual(["", ["Continue with ChatGPT"]]);
  });

  it("offers nothing until it knows how the sign-in stands, also when it is opened again", async () => {
    plan.now = plan.signedIn;
    const { status } = plan;
    for (let i = 0; i < 2; i++) {
      plan.status = () => new Promise(() => {});
      await open();
      panel.draw();
      expect(said()).toBe("");
      panel.close();
      plan.status = status;
      await open();
      expect(said()).toContain("Using ChatGPT plan");
      panel.close();
    }
  });

  it("changes nothing once it is closed", async () => {
    plan.waits = true;
    await open();
    await press("Continue with ChatGPT");
    panel.close();
    expect(plan.calls).toEqual(["sign in", "cancel"]);
    plan.finish();
    await flush();
    expect([said(), changes, offered]).toEqual(["", 0, null]);
  });

  it("says what runs the tasks now, and greets a person once after their first sign-in", async () => {
    tasks = { saved: false, live: null };
    await open();
    await press("Continue with ChatGPT");
    expect(said()).toMatch(/^Signed in\. Choose Save to run tasks on your plan\.Signed in as ada@example\.com/);
    const now = (next: typeof tasks): string => {
      tasks = next;
      panel.draw();
      return said();
    };
    expect(now({ saved: true, live: "Streaming" })).toMatch(/^Signed in\. Streaming runs your tasks now\. To run them on your plan, choose Save, then Use in Settings → Models\./);
    expect(now({ saved: true, live: null })).toMatch(/^Using ChatGPT planYou're using your ChatGPT plan/);
    await press("Got it");
    expect(said()).not.toContain("You're using your ChatGPT plan");
    await press("Sign out");
    await press("Continue with ChatGPT");
    expect([said().includes("Using ChatGPT plan"), said().includes("You're using")]).toEqual([true, false]);
  });

  it("ends its newest sign-in when it is closed, also when an earlier one ends late", async () => {
    const ends: ((kept: boolean) => void)[] = [];
    plan.signIn = () => new Promise((resolve) => ends.push(resolve));
    await open();
    await press("Continue with ChatGPT");
    await press("Cancel");
    await press("Continue with ChatGPT");
    ends[0]!(false);
    await flush();
    expect(said()).toContain("Finish signing in in your browser.");
    panel.close();
    expect(plan.calls).toEqual(["cancel", "cancel"]);
  });

  it("does not wait again because of an answer from before Cancel", async () => {
    plan.waits = true;
    await open();
    await press("Continue with ChatGPT");
    let answer = (): void => {};
    const { status } = plan;
    plan.status = () => new Promise((resolve) => (answer = () => resolve({ ...signedOut, known: false, waiting: true })));
    plan.becomes({});
    plan.status = status;
    plan.cancel = async () => {};
    await press("Cancel");
    answer();
    await flush();
    expect(buttons()).toEqual(["Continue with ChatGPT"]);
  });

  it("offers no model while the sign-in cannot be read", async () => {
    plan.now = plan.signedIn;
    await open();
    expect(panel.ready()).toBe(true);
    plan.unreadable = new CoreError("The keychain is locked");
    plan.becomes({});
    await flush();
    expect([panel.ready(), buttons()]).toEqual([false, ["Try again"]]);
  });

  it("leaves the keyboard on the button it was on", async () => {
    plan.now = plan.signedIn;
    await open();
    const signOut = (): HTMLButtonElement => [...panel.node.querySelectorAll("button")].find((each) => each.textContent === "Sign out")!;
    signOut().focus();
    plan.becomes({});
    await flush();
    expect(document.activeElement).toBe(signOut());
  });
});
