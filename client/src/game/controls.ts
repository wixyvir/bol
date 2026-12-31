export type Action = "interact" | "close" | "use" | "drop" | "chat" | "reply1" | "reply2" | "reply3";

// Physical keys (``code``), so movement works on AZERTY; E, R and F sit in the same place on both.
const ACTIONS: Record<string, Action> = {
  KeyE: "interact",
  KeyR: "use",
  KeyF: "drop",
  Enter: "chat",
  NumpadEnter: "chat",
  Digit1: "reply1",
  Digit2: "reply2",
  Digit3: "reply3",
};

const TALK_KEY = "KeyV";

/**
 * Keyboard and mouse input for a third-person camera.
 *
 * WASD / arrows move relative to where the camera looks. Click the canvas to capture the mouse
 * (pointer lock) and look around; Esc releases it. The wheel zooms. E, Shift+E, R, F, Enter and
 * 1 to 3 are actions; V is held to talk.
 */
export class Controls {
  yaw = Math.PI; // camera starts behind the avatar, looking towards +Z
  pitch = 0.35;
  distance = 7;
  private readonly keys = new Set<string>();
  private readonly abort = new AbortController();

  constructor(
    private readonly canvas: HTMLElement,
    onAction: (action: Action) => void,
    /** The push-to-talk key went down or up. */
    onTalk: (down: boolean) => void,
  ) {
    const signal = this.abort.signal;
    window.addEventListener(
      "keydown",
      (e) => {
        if (isTyping(e)) return;
        this.keys.add(e.code);
        if (e.code === TALK_KEY && !e.repeat && !e.ctrlKey && !e.metaKey && !e.altKey) onTalk(true);
        const action = e.code === "KeyE" && e.shiftKey ? "close" : ACTIONS[e.code];
        if (!action || e.repeat || e.ctrlKey || e.metaKey || e.altKey) return;
        // Enter on a focused button presses that button, nothing else.
        if (action === "chat" && e.target instanceof HTMLButtonElement) return;
        e.preventDefault(); // or the key that opens the chat would also type into it
        onAction(action);
      },
      { signal },
    );
    window.addEventListener(
      "keyup",
      (e) => {
        this.keys.delete(e.code);
        if (e.code === TALK_KEY) onTalk(false);
      },
      { signal },
    );
    window.addEventListener(
      "blur", // no keyup will come: do not keep walking, or listening
      () => {
        this.keys.clear();
        onTalk(false);
      },
      { signal },
    );
    canvas.addEventListener("click", () => this.captureMouse(), { signal });
    document.addEventListener(
      "mousemove",
      (e) => {
        if (document.pointerLockElement !== canvas) return;
        this.yaw -= e.movementX * 0.0025;
        this.pitch = clamp(this.pitch + e.movementY * 0.0025, -0.2, 1.2);
      },
      { signal },
    );
    canvas.addEventListener(
      "wheel",
      (e) => {
        e.preventDefault();
        this.distance = clamp(this.distance + e.deltaY * 0.01, 3, 15);
      },
      { passive: false, signal },
    );
  }

  /** Remove every listener this instance added. */
  dispose(): void {
    this.abort.abort();
    this.keys.clear();
    this.releaseMouse();
  }

  captureMouse(): void {
    // Browsers refuse for a moment after Esc; the player just clicks again. Older ones return
    // undefined instead of a promise.
    void Promise.resolve(this.canvas.requestPointerLock()).catch(() => {});
  }

  /** Let go of the mouse. Returns whether it was captured. */
  releaseMouse(): boolean {
    if (document.pointerLockElement !== this.canvas) return false;
    document.exitPointerLock();
    return true;
  }

  /** Unit movement vector on the XZ plane in world space, or [0, 0] when idle. */
  moveDirection(): [number, number] {
    const f = Number(this.down("KeyW", "ArrowUp")) - Number(this.down("KeyS", "ArrowDown"));
    const r = Number(this.down("KeyD", "ArrowRight")) - Number(this.down("KeyA", "ArrowLeft"));
    if (f === 0 && r === 0) return [0, 0];
    // The camera sits at (sin yaw, cos yaw) from the avatar, so it looks the opposite way.
    const fx = -Math.sin(this.yaw);
    const fz = -Math.cos(this.yaw);
    const x = fx * f - fz * r;
    const z = fz * f + fx * r;
    const len = Math.hypot(x, z);
    return [x / len, z / len];
  }

  private down(...codes: string[]): boolean {
    return codes.some((c) => this.keys.has(c));
  }
}

function clamp(v: number, lo: number, hi: number): number {
  return Math.min(hi, Math.max(lo, v));
}

function isTyping(e: KeyboardEvent): boolean {
  const t = e.target;
  return t instanceof HTMLInputElement || t instanceof HTMLTextAreaElement;
}
