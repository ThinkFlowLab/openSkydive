import type { AgentCommand, AgentEvent } from "../core/protocol";

export type EventListener = (event: AgentEvent) => void;

/** How the overlay talks to an agent. The overlay knows nothing about who is behind it. */
export interface AgentTransport {
  send(command: AgentCommand, fromBar?: boolean): void;
  /** Subscribes to events; the returned function unsubscribes. */
  onEvent(listener: EventListener): () => void;
}
