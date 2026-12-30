import { expect, it } from "vitest";
import { characterIdeas, MAX_CHARACTER_CHARS, preferredLanguage } from "../src/ui/texts";

it("offers the browser's language when a room can have it", () => {
  expect(preferredLanguage(["fr-CA", "en"])).toBe("fr");
  expect(preferredLanguage(["ja", "pt-BR"])).toBe("pt");
  expect(preferredLanguage(["ja"])).toBe("en");
  expect(preferredLanguage([])).toBe("en");
});

it("turns the ideas box into what the server accepts", () => {
  expect(characterIdeas("  a\tpirate \n\n \na thief\r\na third", 2)).toEqual(["a pirate", "a thief"]);
  expect(characterIdeas("x".repeat(200), 5)).toEqual(["x".repeat(MAX_CHARACTER_CHARS)]);
});
