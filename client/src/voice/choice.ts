/** What this player wants, remembered on this device. Voice is off until they turn it on. */
export type VoiceFeature = "listen" | "talk";

const key = (feature: VoiceFeature): string => `bol.voice.${feature}`;

export function wants(feature: VoiceFeature): boolean {
  return localStorage.getItem(key(feature)) === "on";
}

export function remember(feature: VoiceFeature, on: boolean): void {
  if (on) localStorage.setItem(key(feature), "on");
  else localStorage.removeItem(key(feature));
}
