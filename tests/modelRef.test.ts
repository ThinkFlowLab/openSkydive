import { describe, expect, it } from "vitest";
import { DEMO_MODEL, formatModelRef, isDemoModel } from "../src/core/modelRef";

describe("the Demo model", () => {
  it("is demo/scripted", () => {
    expect(DEMO_MODEL).toEqual({ provider: "demo", model: "scripted" });
    expect(isDemoModel(DEMO_MODEL)).toBe(true);
    expect(isDemoModel({ provider: "ollama", model: "llama3" })).toBe(false);
  });
});

describe("formatModelRef", () => {
  it("joins the provider and a model id that itself contains a slash", () => {
    expect(formatModelRef({ provider: "openrouter", model: "anthropic/claude-haiku-5.5" })).toBe(
      "openrouter/anthropic/claude-haiku-5.5",
    );
  });
});
