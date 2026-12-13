import { el } from "./dom";

const NAME_KEY = "bol.displayName";

function panel(...children: (Node | string)[]): HTMLElement {
  return el("div", { className: "screen" }, [el("div", { className: "panel" }, children)]);
}

/** Landing page: create a room and go to its link. */
export function landingScreen(onCreate: () => Promise<void>): HTMLElement {
  const button = el("button", { text: "Create a room", attrs: { type: "button" } });
  const error = el("p", { className: "error" });
  button.addEventListener("click", () => {
    button.disabled = true;
    error.textContent = "";
    onCreate().catch((e: unknown) => {
      error.textContent = `Could not create a room: ${String(e)}`;
      button.disabled = false;
    });
  });
  return panel(
    el("h1", { text: "BOL" }),
    el("p", { text: "Explore a small world with friends. Create a room, then share its link." }),
    button,
    error,
  );
}

/** Ask for a display name before joining. The last name used is remembered on this device. */
export function joinScreen(roomId: string, onJoin: (name: string) => void): HTMLElement {
  const input = el("input", {
    attrs: { maxlength: "20", required: "", autocomplete: "nickname", placeholder: "Your name" },
  });
  input.value = localStorage.getItem(NAME_KEY) ?? "";
  const form = el("form", {}, [input, el("button", { text: "Join", attrs: { type: "submit" } })]);
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    const name = input.value.trim().replace(/[<>]/g, "");
    if (!name) return;
    localStorage.setItem(NAME_KEY, name);
    onJoin(name);
  });
  queueMicrotask(() => input.focus());
  return panel(el("h1", { text: "BOL" }), el("p", { text: `Joining room ${roomId}` }), form);
}

export function messageScreen(title: string, text: string, action?: { label: string; href: string }): HTMLElement {
  const children: (Node | string)[] = [el("h1", { text: title }), el("p", { text })];
  if (action) children.push(el("a", { className: "button", text: action.label, attrs: { href: action.href } }));
  return panel(...children);
}
