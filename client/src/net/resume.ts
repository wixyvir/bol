/**
 * The token that lets this tab come back to a room as the same player after a refresh.
 * sessionStorage: it survives a refresh and is not shared with other tabs or players.
 */
const key = (roomId: string): string => `bol.resume.${roomId}`;

export function resumeToken(roomId: string): string | null {
  return sessionStorage.getItem(key(roomId));
}

export function saveResumeToken(roomId: string, token: string): void {
  sessionStorage.setItem(key(roomId), token);
}
