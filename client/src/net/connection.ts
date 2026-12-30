import type { ClientMessage, ServerMessage } from "../protocol";

export type CloseInfo = { code: number; reason: string };

export interface ConnectionHandlers {
  onMessage(msg: ServerMessage): void;
  onClose(info: CloseInfo): void;
}

/** Typed wrapper around the room WebSocket. Sends ``join`` as soon as the socket opens. */
export class Connection {
  private readonly ws: WebSocket;

  constructor(roomId: string, name: string, resumeToken: string | null, handlers: ConnectionHandlers) {
    const scheme = location.protocol === "https:" ? "wss" : "ws";
    this.ws = new WebSocket(`${scheme}://${location.host}/ws/rooms/${encodeURIComponent(roomId)}`);
    this.ws.addEventListener("open", () => this.send({ type: "join", name, resume_token: resumeToken }));
    this.ws.addEventListener("message", (ev: MessageEvent<string>) => {
      let msg: ServerMessage;
      try {
        msg = JSON.parse(ev.data) as ServerMessage;
      } catch {
        console.warn("ignoring malformed server message", ev.data);
        return;
      }
      handlers.onMessage(msg);
    });
    this.ws.addEventListener("close", (ev) => handlers.onClose({ code: ev.code, reason: ev.reason }));
  }

  send(msg: ClientMessage): void {
    if (this.ws.readyState === WebSocket.OPEN) this.ws.send(JSON.stringify(msg));
  }

  sendAudio(frame: ArrayBuffer): void {
    if (this.ws.readyState === WebSocket.OPEN) this.ws.send(frame);
  }

  close(): void {
    this.ws.close(1000);
  }
}
