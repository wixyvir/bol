/** What the computer can draw, so that the game stays smooth without a good graphics card. */

/** Whether a WebGL renderer name means that the processor does the drawing. */
export function isSoftware(renderer: string): boolean {
  return /swiftshader|llvmpipe|softpipe|swrast|software|basic render/i.test(renderer);
}

/** Whether this browser has no graphics card to use. One that hides the name counts as having one:
 * ``SlowFrames`` finds out if that is wrong. */
export function drawsInSoftware(): boolean {
  const gl = document.createElement("canvas").getContext("webgl2");
  if (!gl) return false;
  const info = gl.getExtension("WEBGL_debug_renderer_info");
  const name = String(gl.getParameter(info?.UNMASKED_RENDERER_WEBGL ?? gl.RENDERER));
  gl.getExtension("WEBGL_lose_context")?.loseContext();
  return isSoftware(name);
}

const SLOW_FRAME_S = 0.05;
const TOO_MANY = 20;

/** Notices when frames stay slow, not just one while something loads. */
export class SlowFrames {
  private inARow = 0;

  /** Count a frame. True once ``TOO_MANY`` in a row took too long. */
  add(seconds: number): boolean {
    this.inARow = seconds > SLOW_FRAME_S ? this.inARow + 1 : 0;
    return this.inARow >= TOO_MANY;
  }
}
