import type { SettingsMsg } from "../protocol";

export type Language = SettingsMsg["language"];
export type Tone = SettingsMsg["tones"][number];

/** Languages a room can have, under the name their speakers use. */
export const LANGUAGES: Record<Language, string> = {
  en: "English",
  fr: "Français",
  es: "Español",
  de: "Deutsch",
  it: "Italiano",
  pt: "Português",
  nl: "Nederlands",
};

export const TONES: Tone[] = [
  "fun",
  "scary",
  "mysterious",
  "absurd",
  "dramatic",
  "romantic",
  "melancholic",
  "violent",
];
export const MAX_TONES = 3;
export const MAX_CONTEXT_CHARS = 500;
export const MAX_CHARACTER_CHARS = 80;

interface GoalTexts {
  find: string;
  found: string;
  /** Before something to do, such as "Light the campfire". */
  act: string;
  done: string;
  nothing: string;
}

/** The goal card speaks the room's language, like the bots. What to find or do follows each text,
 * so it needs no grammatical agreement. */
export const GOAL_TEXTS: Record<Language, GoalTexts> = {
  en: {
    find: "Your secret goal: find",
    found: "Found:",
    act: "Your secret goal:",
    done: "Done:",
    nothing: "Nothing left to find this round: enjoy the view.",
  },
  fr: {
    find: "Votre objectif secret, à trouver :",
    found: "Trouvé :",
    act: "Votre objectif secret :",
    done: "Accompli :",
    nothing: "Il n'y a plus rien à trouver dans cette manche : profitez de la vue.",
  },
  es: {
    find: "Tu objetivo secreto, encuentra:",
    found: "Encontrado:",
    act: "Tu objetivo secreto:",
    done: "Hecho:",
    nothing: "No queda nada por encontrar en esta ronda: disfruta de las vistas.",
  },
  de: {
    find: "Dein geheimes Ziel, zu finden:",
    found: "Gefunden:",
    act: "Dein geheimes Ziel:",
    done: "Geschafft:",
    nothing: "In dieser Runde gibt es nichts mehr zu finden: Genieß die Aussicht.",
  },
  it: {
    find: "Il tuo obiettivo segreto, da trovare:",
    found: "Trovato:",
    act: "Il tuo obiettivo segreto:",
    done: "Fatto:",
    nothing: "Non c'è più nulla da trovare in questo turno: goditi il panorama.",
  },
  pt: {
    find: "O teu objetivo secreto, a encontrar:",
    found: "Encontrado:",
    act: "O teu objetivo secreto:",
    done: "Feito:",
    nothing: "Não há mais nada para encontrar nesta ronda: aprecia a vista.",
  },
  nl: {
    find: "Jouw geheime doel, te vinden:",
    found: "Gevonden:",
    act: "Jouw geheime doel:",
    done: "Gelukt:",
    nothing: "Er valt deze ronde niets meer te vinden: geniet van het uitzicht.",
  },
};

/** The first language the browser asks for that a room can have. */
export function preferredLanguage(wanted: readonly string[]): Language {
  for (const tag of wanted) {
    const code = tag.slice(0, 2).toLowerCase();
    if (code in LANGUAGES) return code as Language;
  }
  return "en";
}

/** One idea per line, as the server accepts them. */
export function characterIdeas(text: string, max: number): string[] {
  return text
    .split("\n")
    .map((line) => line.replace(/\s+/g, " ").trim().slice(0, MAX_CHARACTER_CHARS).trim())
    .filter(Boolean)
    .slice(0, max);
}
