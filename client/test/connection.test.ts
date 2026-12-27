import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { Connection } from "../src/net/connection";
import type { ServerMessage } from "../src/protocol";

/** Minimal stand-in for the browser WebSocket. */
class FakeSocket extends EventTarget {
  static readonly OPEN = 1;
  static last: FakeSocket | undefined;
  readyState = 0;
  sent: string[] = [];
  closedWith: number | undefined;

  constructor(readonly url: string) {
    super();
    FakeSocket.last = this;
  }

  send(data: string): void {
    this.sent.push(data);
  }

  close(code: number): void {
    this.closedWith = code;
  }

  open(): void {
    this.readyState = FakeSocket.OPEN;
    this.dispatchEvent(new Event("open"));
  }

  receive(data: string): void {
    this.dispatchEvent(Object.assign(new Event("message"), { data }));
  }

  serverClose(code: number): void {
    this.dispatchEvent(Object.assign(new Event("close"), { code, reason: "" }));
  }
}

describe("Connection", () => {
  beforeEach(() => {
    vi.stubGlobal("WebSocket", FakeSocket);
    vi.stubGlobal("location", { protocol: "https:", host: "bol.test" });
  });
  afterEach(() => vi.unstubAllGlobals());

  function connect() {
    const messages: ServerMessage[] = [];
    const closes: number[] = [];
    const conn = new Connection("abcd234567", "Ana", "t0ken", {
      onMessage: (m) => messages.push(m),
      onClose: ({ code }) => closes.push(code),
    });
    return { conn, socket: FakeSocket.last!, messages, closes };
  }

  it("connects over wss to the room and sends join once open", () => {
    const { socket } = connect();
    expect(socket.url).toBe("wss://bol.test/ws/rooms/abcd234567");
    expect(socket.sent).toEqual([]);
    socket.open();
    expect(socket.sent.map((s) => JSON.parse(s))).toEqual([{ type: "join", name: "Ana", resume_token: "t0ken" }]);
  });

  it("delivers server messages and skips malformed ones", () => {
    const { socket, messages } = connect();
    vi.spyOn(console, "warn").mockImplementation(() => {});
    socket.receive("{not json");
    socket.receive('{"type":"player_left","player_id":"p1","new_host_id":null}');
    expect(messages).toEqual([{ type: "player_left", player_id: "p1", new_host_id: null }]);
  });

  it("does not send before the socket is open", () => {
    const { conn, socket } = connect();
    conn.send({ type: "move", position: [0, 0, 0], rotation: 0, seq: 1 });
    expect(socket.sent).toEqual([]);
  });

  it("reports the close code and closes cleanly on request", () => {
    const { conn, socket, closes } = connect();
    socket.serverClose(4409);
    expect(closes).toEqual([4409]);
    conn.close();
    expect(socket.closedWith).toBe(1000);
  });
});
