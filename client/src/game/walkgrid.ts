/** Client copy of the server's walkability grid (see server/src/bol/world/scene.py). */

export interface WalkGridData {
  origin: [number, number];
  cell_size: number;
  width: number;
  height: number;
  rows: string[];
}

export interface SceneManifest {
  version: number;
  name: string;
  grid: WalkGridData;
  /** Same cells, ``#`` where one can see through; null without walls. */
  sight: WalkGridData | null;
  objects: {
    id: string;
    description: string;
    position: [number, number, number];
    /** What it does with fire and water, if anything. */
    role: "tinder" | "light" | "vessel" | null;
  }[];
  spots: { id: string; inside: string | null; position: [number, number, number] }[];
  fixtures: {
    id: string;
    description: string;
    position: [number, number, number];
    kind: "door" | "container" | "fire" | "water";
    /** How close one has to be, when that is not arm's length. */
    radius: number | null;
    /** What a player may have to do with it, as their goal says it. */
    task: string;
    /** What a closed door blocks, as [column, row] of the grid. */
    cells: [number, number][];
    key: string | null;
    forced_by: string | null;
  }[];
  places: { id: string; description: string; position: [number, number, number]; radius: number }[];
}

export class WalkGrid {
  /** Cells that are blocked for now, by closed doors. */
  private readonly shut = new Set<number>();

  constructor(private readonly data: WalkGridData) {}

  /** Replace the cells that are blocked for now. */
  block(cells: Iterable<[number, number]>): void {
    this.shut.clear();
    for (const [i, j] of cells) this.shut.add(j * this.data.width + i);
  }

  isWalkable(x: number, z: number): boolean {
    return this.cellWalkable(...this.cellOf(x, z));
  }

  /**
   * True when every cell the segment crosses is walkable. Mirrors the server's
   * ``WalkGrid.segment_walkable`` (grid DDA, corners need both side cells free), so the client
   * never predicts a move the server will refuse.
   */
  segmentWalkable(x0: number, z0: number, x1: number, z1: number): boolean {
    let [i, j] = this.cellOf(x0, z0);
    const [iEnd, jEnd] = this.cellOf(x1, z1);
    if (!this.cellWalkable(i, j)) return false;
    const { origin, cell_size: cs } = this.data;
    const dx = x1 - x0;
    const dz = z1 - z0;
    const stepI = dx > 0 ? 1 : -1;
    const stepJ = dz > 0 ? 1 : -1;
    let tMaxX = dx ? (origin[0] + (i + (dx > 0 ? 1 : 0)) * cs - x0) / dx : Infinity;
    let tMaxZ = dz ? (origin[1] + (j + (dz > 0 ? 1 : 0)) * cs - z0) / dz : Infinity;
    const tDx = dx ? cs / Math.abs(dx) : Infinity;
    const tDz = dz ? cs / Math.abs(dz) : Infinity;

    for (let n = Math.abs(iEnd - i) + Math.abs(jEnd - j); n > 0; n--) {
      if (i === iEnd && j === jEnd) break;
      // Only finite distances can meet at a corner: a move along one axis has an
      // infinite tMax on the other, and Infinity <= Infinity would make every step a corner.
      const corner = Number.isFinite(tMaxX + tMaxZ) && Math.abs(tMaxX - tMaxZ) <= 1e-9 * Math.max(1, tMaxX);
      if (corner) {
        if (!(this.cellWalkable(i + stepI, j) && this.cellWalkable(i, j + stepJ))) return false;
        i += stepI;
        j += stepJ;
        tMaxX += tDx;
        tMaxZ += tDz;
      } else if (tMaxX < tMaxZ) {
        i += stepI;
        tMaxX += tDx;
      } else {
        j += stepJ;
        tMaxZ += tDz;
      }
      if (!this.cellWalkable(i, j)) return false;
    }
    return true;
  }

  /**
   * Resolve a move from (x, z) by (dx, dz), sliding along walls: if the full step is blocked,
   * try each axis on its own so players glide along obstacles instead of sticking to them.
   */
  slide(x: number, z: number, dx: number, dz: number): [number, number] {
    if (this.segmentWalkable(x, z, x + dx, z + dz)) return [x + dx, z + dz];
    if (dx !== 0 && this.segmentWalkable(x, z, x + dx, z)) return [x + dx, z];
    if (dz !== 0 && this.segmentWalkable(x, z, x, z + dz)) return [x, z + dz];
    return [x, z];
  }

  private cellOf(x: number, z: number): [number, number] {
    const { origin, cell_size } = this.data;
    return [Math.floor((x - origin[0]) / cell_size), Math.floor((z - origin[1]) / cell_size)];
  }

  private cellWalkable(i: number, j: number): boolean {
    const { width, height, rows } = this.data;
    return i >= 0 && i < width && j >= 0 && j < height && rows[j]?.[i] === "#" && !this.shut.has(j * width + i);
  }
}
