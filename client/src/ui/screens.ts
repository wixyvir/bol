import { el } from "./dom";
import { type Language, LANGUAGES, MAX_CONTEXT_CHARS, preferredLanguage } from "./texts";

const NAME_KEY = "bol.displayName";

function panel(...children: (Node | string)[]): HTMLElement {
  return el("div", { className: "screen" }, [el("div", { className: "panel" }, children)]);
}

export interface NewRoom {
  language: Language;
  context: string;
}

/** The server has a password for creating rooms, and it is another one. */
export class WrongPasswordError extends Error {}

/** Landing page: say what the room is about, create it and go to its link. */
export function landingScreen(
  needsPassword: boolean,
  onCreate: (room: NewRoom, password: string) => Promise<void>,
): HTMLElement {
  const language = el(
    "select",
    { attrs: { name: "language" } },
    Object.entries(LANGUAGES).map(([code, name]) => el("option", { text: name, attrs: { value: code } })),
  );
  language.value = preferredLanguage(navigator.languages);
  const context = el("textarea", {
    attrs: {
      name: "context",
      rows: "3",
      maxlength: String(MAX_CONTEXT_CHARS),
      placeholder: "A fishing village the night after a storm; everyone is on edge.",
    },
  });
  const password = el("input", {
    attrs: { type: "password", name: "password", required: "", autocomplete: "current-password" },
  });
  const passwordField = el("label", { className: "field" }, [
    el("span", { text: "Password" }),
    password,
    el("small", { text: "Only needed to create a room. Your friends join with the link alone." }),
  ]);
  const button = el("button", { text: "Create a room", attrs: { type: "submit" } });
  const error = el("p", { className: "error", attrs: { role: "alert" } });
  const form = el("form", { className: "create" }, [
    el("label", { className: "field" }, [el("span", { text: "Language of the characters" }), language]),
    el("label", { className: "field" }, [
      el("span", { text: "Context (optional)" }),
      context,
      el("small", { text: "The story of your game. Every player can read it, and the AI bots live in it." }),
    ]),
    ...(needsPassword ? [passwordField] : []),
    button,
  ]);
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    button.disabled = true;
    error.textContent = "";
    onCreate({ language: language.value as Language, context: context.value }, password.value).catch((e: unknown) => {
      const wrong = e instanceof WrongPasswordError;
      error.textContent = wrong ? "Wrong password." : `Could not create a room: ${String(e)}`;
      button.disabled = false;
      if (wrong) password.select();
    });
  });
  return panel(
    el("h1", { text: "BOL" }),
    el("p", { text: "Explore a small world with friends. Create a room, then share its link." }),
    form,
    error,
  );
}

/** Ask for a display name before joining. The last name used is remembered on this device. */
export function joinScreen(roomId: string, about: NewRoom, onJoin: (name: string) => void): HTMLElement {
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
  const story = about.context ? [el("p", { className: "context", text: about.context })] : [];
  return panel(
    el("h1", { text: "BOL" }),
    el("p", { text: `Joining room ${roomId}. The characters speak ${LANGUAGES[about.language]}.` }),
    ...story,
    form,
  );
}

export function messageScreen(title: string, text: string, action?: { label: string; href: string }): HTMLElement {
  const children: (Node | string)[] = [el("h1", { text: title }), el("p", { text })];
  if (action) children.push(el("a", { className: "button", text: action.label, attrs: { href: action.href } }));
  return panel(...children);
}
