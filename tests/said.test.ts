import { describe, expect, it } from "vitest";
import { classifyModelConnection, modelCheckHint, type LocalModelStatus } from "../src/settings/api";
import { englishOf, wordsOf, type Said } from "../src/core/said";
import { asCore } from "./asCore";

describe("what the core says", () => {
  const missing = asCore("core.setup.key.missing", { variable: "OPENAI_API_KEY" });

  it("is shown in the interface's language, and read as English by code", () => {
    expect(wordsOf(missing, "zh-CN")).toBe("模型密钥：钥匙串和环境变量中均未找到 OPENAI_API_KEY");
    expect([wordsOf(missing, "en"), englishOf(missing)]).toEqual(Array(2).fill("Model key: OPENAI_API_KEY not found in the keychain or the environment"));
  });

  it("is translated within another sentence too", () => {
    const row = asCore("core.setup.runtime.problem", { problem: asCore("core.setup.runtime.notWorking", { path: "/x/python3" }) });
    expect(wordsOf(row, "zh-CN")).toBe("助手运行环境：在 /x/python3 未找到或无法运行");
    expect(englishOf(row)).toBe("Agent runtime: not found or not working at /x/python3");
  });

  it("stays as it came when it is from elsewhere", () => {
    expect([wordsOf("errno {5}", "zh-CN"), englishOf("errno {5}"), wordsOf("", "zh-CN")]).toEqual(["errno {5}", "errno {5}", ""]);
  });

  it.each<[string, string, Record<string, Said>]>([
    ["a code this page does not know", "core.setup.key.later", {}],
    ["a code of a group", "core.setup.key", {}],
    ["a code that is a name every object has", "core.setup.toString", {}],
    ["an empty code", "", {}],
    ["a value that is missing", "core.setup.key.missing", {}],
  ])("is the English sentence for %s", (_, code, values) => {
    expect(wordsOf({ text: "It broke.", say: { code, values } }, "zh-CN")).toBe("It broke.");
  });

  it("takes a value as it is, whatever characters it has", () => {
    for (const odd of ["{variable}", "$&", "שלום", "", "x".repeat(5000)]) {
      expect(wordsOf(asCore("core.setup.key.missing", { variable: odd }), "zh-CN")).toBe(`模型密钥：钥匙串和环境变量中均未找到 ${odd}`);
    }
  });
});

describe("the verdict on the model's connection", () => {
  const reply = (tested: boolean | undefined, text: Said, name = "model_reply"): LocalModelStatus[] =>
    [{ name, status: "ok", text, fix: null, tested } as LocalModelStatus];

  it("reads whether the check was made, not its words", () => {
    expect(classifyModelConnection(reply(false, "Ответ модели: не проверялся"), true)).toBe("not_tested");
    expect(classifyModelConnection(reply(false, "Configured.", "realtime"), true)).toBe("not_tested");
    expect(classifyModelConnection(reply(true, "The model said: not tested, not tried"), true)).toBe("verified");
  });

  it("is not verified by a row that does not say so", () => {
    expect(classifyModelConnection(reply(undefined, "answered"), true)).toBe("not_tested");
  });
});

it("finds what to do next in the provider's words, also where the row is shown in another language", () => {
  const refused = (reason: string): string =>
    modelCheckHint({ name: "model_reply", status: "missing", text: asCore("core.setup.reply.failed", { reason }), fix: reason, tested: true }, "zh-CN");
  expect([refused("HTTP 401"), refused("HTTP 404"), refused("hm")]).toEqual([" — 请检查服务商和 API 密钥。", " — 请检查模型 ID、服务地址和模型访问权限。", ""]);
});

it("shows how to fix a check in the interface's language", () => {
  const row: LocalModelStatus = { name: "model", status: "missing", text: asCore("core.setup.model.problem", { model: "a/b", problem: "gone" }), fix: asCore("core.setup.model.fix"), tested: true };
  expect(modelCheckHint(row, "zh-CN")).toBe(" — 请到 设置 → 模型 选择模型。");
});
