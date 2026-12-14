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
}

export class WalkGrid {
  constructor(private readonly data: WalkGridData) {}

  isWalkable(x: number, z: number): boolean {
    const { origin, cell_size, width, height, rows } = this.data;
    const i = Math.floor((x - origin[0]) / cell_size);
    const j = Math.floor((z - origin[1]) / cell_size);
    return i >= 0 && i < width && j >= 0 && j < height && rows[j]?.[i] === "#";
  }

  /**
   * Resolve a move from (x, z) by (dx, dz), sliding along walls: if the full step is blocked,
   * try each axis on its own so players glide along obstacles instead of sticking to them.
   */
  slide(x: number, z: number, dx: number, dz: number): [number, number] {
    if (this.isWalkable(x + dx, z + dz)) return [x + dx, z + dz];
    if (dx !== 0 && this.isWalkable(x + dx, z)) return [x + dx, z];
    if (dz !== 0 && this.isWalkable(x, z + dz)) return [x, z + dz];
    return [x, z];
  }
}
