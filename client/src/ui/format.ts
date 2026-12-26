import type { RoundMsg } from "../protocol";

/** Seconds as m:ss. Rounds up, so the clock shows 0:00 only when time is really up. */
export function clockText(seconds: number): string {
  const s = Math.max(0, Math.ceil(seconds));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

export function ordinal(n: number): string {
  const suffix = n % 100 >= 11 && n % 100 <= 13 ? "th" : (["th", "st", "nd", "rd"][n % 10] ?? "th");
  return `${n}${suffix}`;
}

export function endReasonText(reason: RoundMsg["end_reason"]): string {
  switch (reason) {
    case "podium_full":
      return "The podium is full.";
    case "all_finished":
      return "Everyone found their goal.";
    case "time_up":
      return "Time is up.";
    case null:
      return "";
  }
}
