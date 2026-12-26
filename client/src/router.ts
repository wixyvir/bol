/** URL parsing and navigation bookkeeping, kept free of DOM work so it can be unit tested. */

export type Route = { kind: "landing" } | { kind: "room"; roomId: string };

const ROOM_PATH = /^\/r\/([a-z0-9]{4,16})\/?$/;

export function parseRoute(pathname: string): Route {
  const roomId = ROOM_PATH.exec(pathname)?.[1];
  return roomId ? { kind: "room", roomId } : { kind: "landing" };
}

/**
 * Hands out one token per navigation. Async work started for an older navigation checks
 * ``isCurrent`` after each await and stops, so a slow response never paints over a newer page.
 */
export class NavigationGuard {
  private current = 0;

  begin(): number {
    return ++this.current;
  }

  isCurrent(token: number): boolean {
    return token === this.current;
  }
}
