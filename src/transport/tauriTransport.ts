import { parseEvent, serializeCommand, type AgentCommand } from "../core/protocol";
import type { AgentTransport, EventListener } from "./transport";

/** The two things the transport needs from the desktop shell. */
export interface Shell {
  invoke(command: string, args?: Record<string, unknown>): Promise<unknown>;
  listen(event: string, handler: (payload: string) => void): () => void;
}

const EVENT = "agent-event";

/** Talks to the agent through the Rust core, which owns the bridge process. */
export class TauriTransport implements AgentTransport {
  constructor(private readonly shell: Shell) {}

  send(command: AgentCommand, fromBar?: boolean): void {
    void this.shell.invoke("send_command", { line: serializeCommand(command), ...(fromBar ? { fromBar } : {}) });
  }

  onEvent(listener: EventListener): () => void {
    return this.shell.listen(EVENT, (line) => {
      const event = parseEvent(line);
      if (event !== null) listener(event);
    });
  }
}
