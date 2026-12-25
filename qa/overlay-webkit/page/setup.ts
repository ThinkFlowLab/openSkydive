// The product's setup window over a scripted core. The driver opens each page of it and turns the wheel.
import "../../../src/styles/glass.css";
import { PROVIDER_LIST } from "../../../src/core/providers";
import { createWelcomeView, type WelcomeApi } from "../../../src/welcome/welcomeView";
import { FakeVoiceSetup, settle } from "../../../tests/fakeVoiceSetup";

const DOWNLOAD_FAILED =
  "Couldn't download the models: <urlopen error [SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: unable to get local issuer certificate (_ssl.c:1028)>";

const platform = new URLSearchParams(location.search).get("platform") === "mac" ? "mac" : "windows";
const voice = new FakeVoiceSetup();
const api: WelcomeApi = {
  voice,
  streaming: platform === "mac" ? null : { chosen: async () => false, choose: async () => {} },
  dictation: true,
  platform: () => platform,
  permissions: async () => ({ accessibility: true, screen: true }),
  openGuide: async () => {},
  resetPermission: async () => {},
  choice: async () => ({ model: { provider: "openrouter", model: "" }, customAddress: null, taskModel: "configured", privateMode: false }),
  watchSettings: () => {},
  voicePicked: async () => null,
  openShortcut: async () => "Alt+Space",
  recheckKeys: async () => {},
  keyStatus: async (provider) => {
    const variable = PROVIDER_LIST.find(({ id }) => id === provider)?.keyVariable ?? null;
    return { variable, found: variable === null, source: null, addressFound: false };
  },
  storeKey: async () => {},
  saveModel: async () => {},
  checkSetup: async () => [{ name: "model_reply", status: "missing", text: "Model reply: HTTP 401: invalid api key", fix: null }],
  close: () => {},
};

const press = (selector: string): void => (document.querySelector(selector) as HTMLElement).click();
const pressNamed = (name: string): void => ([...document.querySelectorAll("button")].find(({ textContent }) => textContent === name) as HTMLElement).click();

const type = (at: number, text: string): void => void ((document.querySelectorAll(".model-picker input[type=text]")[at] as HTMLInputElement).value = text);
const pressCard = (at: number): void => (document.querySelectorAll(".start-card")[at] as HTMLElement).click();

const setup = {
  /** The page that connects a server of the person's own, after the server refused the key. */
  async refused(): Promise<void> {
    pressCard(1);
    press("input[value=custom]");
    type(0, "https://my-server.example.com/v1");
    type(1, "my-model");
    pressNamed("Connect");
    await settle();
  },
  /** The voice page after the speech models could not be downloaded. */
  async downloadFailed(): Promise<void> {
    pressNamed("Not now");
    await settle();
    press("input[value=cloud]");
    await settle();
    pressNamed("Download");
    voice.fail(DOWNLOAD_FAILED);
    await settle();
  },
  /** The buttons that lead on from this page, and whether each is whole inside the window. */
  buttons: (): { label: string | null; inside: boolean }[] =>
    [...document.querySelectorAll("button")].filter((button) => ["Connect", "Try again", "Save and continue", "Not now", "Back"].includes(button.textContent ?? "")).map((button) => {
      const { top, bottom } = button.getBoundingClientRect();
      return { label: button.textContent, inside: top >= 0 && bottom <= innerHeight };
    }),
  size: (): { page: number; window: number; scrolled: number } => ({ page: document.documentElement.scrollHeight, window: innerHeight, scrolled: scrollY }),
};

declare global {
  interface Window {
    setup: typeof setup;
  }
}

void createWelcomeView(document.getElementById("root") as HTMLElement, api).then(() => (window.setup = setup));
