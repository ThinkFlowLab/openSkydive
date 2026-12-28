import { describe, expect, it } from "vitest";
import type { AgentEvent } from "../src/core/protocol";
import { TauriTransport, type Shell } from "../src/transport/tauriTransport";

class FakeShell implements Shell {
  invoked: { command: string; args: unknown }[] = [];
  private handlers = new Map<string, (payload: string) => void>();
  unlistened: string[] = [];
  invoke(command: string, args?: Record<string, unknown>): Promise<unknown> {
    this.invoked.push({ command, args });
    return Promise.resolve(null);
  }
  listen(event: string, handler: (payload: string) => void): () => void {
    this.handlers.set(event, handler);
    return () => this.unlistened.push(event);
  }
  emit(event: string, payload: string): void {
    this.handlers.get(event)?.(payload);
  }
}

describe("TauriTransport", () => {
  it("hands each command to the core as one line", () => {
    const shell = new FakeShell();
    new TauriTransport(shell).send({ type: "stop", task: "t1" });
    expect(shell.invoked).toEqual([
      { command: "send_command", args: { line: '{"dir":"command","type":"stop","task":"t1"}' } },
    ]);
  });

  it("delivers the events the core passes on", () => {
    const shell = new FakeShell();
    const seen: AgentEvent[] = [];
    new TauriTransport(shell).onEvent((event) => seen.push(event));
    shell.emit("agent-event", '{"dir":"event","type":"thinking","task":"t1"}');
    expect(seen).toEqual([{ type: "thinking", task: "t1" }]);
  });

  it("drops a line that is not an event", () => {
    const shell = new FakeShell();
    const seen: AgentEvent[] = [];
    new TauriTransport(shell).onEvent((event) => seen.push(event));
    shell.emit("agent-event", "Traceback (most recent call last):");
    expect(seen).toEqual([]);
  });

  it("stops listening when unsubscribed", () => {
    const shell = new FakeShell();
    new TauriTransport(shell).onEvent(() => {})();
    expect(shell.unlistened).toEqual(["agent-event"]);
  });
});

it("requests focus transfer with a typed task in a single shell call", () => {
  const shell = new FakeShell();
  new TauriTransport(shell).send({ type: "start", task: "t", mode: "act", text: "next tab", ui: [] }, true);
  expect(shell.invoked).toEqual([{ command: "send_command", args: { fromBar: true, line: expect.any(String) } }]);
});
