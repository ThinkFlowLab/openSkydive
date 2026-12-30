// @vitest-environment jsdom
import { beforeEach, describe, expect, it } from "vitest";
import { CoreError } from "../src/core/said";
import { plansNote } from "../src/settings/plansNotYet";
import { createSettingsView } from "../src/settings/settingsView";
import { ProviderList } from "../src/welcome/providerList";
import { FakeSettingsApi } from "./fakeSettingsApi";
import { FakeWelcomeApi } from "./fakeWelcomeApi";

const flush = async (): Promise<void> => {
  for (let i = 0; i < 6; i++) await new Promise((resolve) => setTimeout(resolve, 0));
};
const link = (root: HTMLElement): HTMLButtonElement => root.querySelector("[data-part=plans-not-yet] button")!;
const NOTE = "Claude and Gemini plans can't be used yet. Ideas and news: openSkydive on GitHub";

beforeEach(() => document.body.replaceChildren());

describe("plans that cannot be used yet", () => {
  it("stand after the ChatGPT plan in setup, and cannot be picked", async () => {
    const list = new ProviderList(new FakeWelcomeApi(), "cloud", "en", false);
    const picked: string[] = [];
    list.onPick((id) => picked.push(id));
    document.body.append(list.node);
    const chips = [...list.node.querySelectorAll<HTMLElement>(".provider-chip")];
    expect(chips.map((each) => each.textContent)).toEqual(
      ["OpenRouter", "Anthropic", "OpenAI", "Google", "DeepSeek", "Other provider", "ChatGPT plan", "Claude planNot available yet", "Gemini planNot available yet"]);
    const [claude, gemini] = chips.slice(-2).map((each) => each.querySelector("input")!);
    expect([claude!.disabled, gemini!.disabled]).toEqual([true, true]);
    expect(chips.map((each) => each.classList.contains("not-yet")).lastIndexOf(false)).toBe(6); // the others keep their colour, also while saving
    claude!.click();
    expect([picked, claude!.checked]).toEqual([[], false]);
    expect(list.node.querySelector("[data-part=plans-not-yet]")!.textContent).toBe("News on both plans: openSkydive on GitHub"); // the tiles say that they are not available
  });

  it("are not named for a server of the person's own", () => {
    const list = new ProviderList(new FakeWelcomeApi(), "own", "en", false);
    expect(list.node.textContent).not.toMatch(/Claude|Gemini/);
  });

  it("end the list of providers in Settings, and cannot be picked", async () => {
    const api = new FakeSettingsApi();
    const root = document.createElement("main");
    document.body.append(root);
    await createSettingsView(root, api, "models", false);
    await flush();
    const options = [...root.querySelectorAll<HTMLOptionElement>(".model-picker select option")];
    expect(options[0]!.closest("select")!.getAttribute("aria-label")).toBe("Provider"); // and not the note below it
    expect(options.slice(-4).map((each) => [each.textContent, each.disabled])).toEqual([
      ["Custom server", false], ["ChatGPT plan", false], ["Claude plan (not available yet)", true], ["Gemini plan (not available yet)", true]]);
    link(root).click();
    await flush();
    expect([api.repositoryOpens, root.querySelector("[data-part=plans-not-yet]")!.textContent]).toEqual([1, NOTE]);
  });

  it("say why the page on GitHub did not open, and once", async () => {
    let fails = true;
    const note = plansNote(async () => { if (fails) throw new CoreError("Could not open GitHub"); }, "en", "{link}");
    document.body.append(note);
    link(document.body).click();
    link(document.body).click();
    await flush();
    expect([...note.querySelectorAll("[role=alert]")].map((each) => each.textContent)).toEqual(["Could not open GitHub"]);
    fails = false;
    link(document.body).click();
    await flush();
    expect(note.querySelector("[role=alert]")).toBeNull();
  });
});
