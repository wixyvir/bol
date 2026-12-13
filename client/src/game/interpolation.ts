/**
 * Snapshot interpolation for remote entities.
 *
 * Remote players are rendered slightly in the past (``delay`` seconds) so there are always two
 * server snapshots to blend between, which hides network jitter. Server time is mapped to the
 * local clock with the smallest observed (receive time - server time) offset, i.e. the sample
 * that travelled fastest; clock drift is negligible over a 10 minute round.
 */

export interface Pose {
  position: [number, number, number];
  rotation: number;
}

interface Sample extends Pose {
  t: number;
}

const MAX_SAMPLES = 32;

export class ServerClock {
  private offset = Number.POSITIVE_INFINITY;

  observe(serverTime: number, localTime: number): void {
    this.offset = Math.min(this.offset, localTime - serverTime);
  }

  toServer(localTime: number): number {
    return Number.isFinite(this.offset) ? localTime - this.offset : Number.NaN;
  }
}

export class PoseBuffer {
  private samples: Sample[] = [];

  push(serverTime: number, pose: Pose): void {
    const last = this.samples.at(-1);
    if (last && serverTime <= last.t) return; // out of order or duplicate
    this.samples.push({ t: serverTime, ...pose });
    if (this.samples.length > MAX_SAMPLES) this.samples.shift();
  }

  /** Pose at the given server time; holds the newest pose when the buffer runs dry. */
  sample(serverTime: number): Pose | undefined {
    const s = this.samples;
    const first = s[0];
    const last = s.at(-1);
    if (!first || !last) return undefined;
    if (Number.isNaN(serverTime) || serverTime >= last.t) return last;
    if (serverTime <= first.t) return first;
    let i = s.length - 2;
    while (i > 0 && s[i]!.t > serverTime) i--;
    const a = s[i]!;
    const b = s[i + 1]!;
    const k = (serverTime - a.t) / (b.t - a.t);
    return {
      position: [
        a.position[0] + (b.position[0] - a.position[0]) * k,
        a.position[1] + (b.position[1] - a.position[1]) * k,
        a.position[2] + (b.position[2] - a.position[2]) * k,
      ],
      rotation: lerpAngle(a.rotation, b.rotation, k),
    };
  }
}

/** Interpolate angles the short way round (so 350° → 10° turns 20°, not 340°). */
export function lerpAngle(a: number, b: number, k: number): number {
  let d = (b - a) % (2 * Math.PI);
  if (d > Math.PI) d -= 2 * Math.PI;
  if (d < -Math.PI) d += 2 * Math.PI;
  return a + d * k;
}
