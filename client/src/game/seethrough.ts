import * as THREE from "three";

/** How far before the avatar the hole ends, so that what they stand next to stays whole. */
const STOP_SHORT_M = 0.9;
/** What is lower than this stays: the ground, and the foot of a wall to know that it is there. */
const FOOT_M = 0.5;
/** What is nearer to the camera than this goes too: the camera is inside a tree. */
const CLOSE_M = 3.5;
/** How wide the hole is. Indoors all of the near wall has to go, not a part of it. */
const OUTDOORS_M = 1.3;
const INDOORS_M = 4.5;

/**
 * Opens a hole in whatever stands between the camera and your avatar: a tree, a wall, a cliff.
 *
 * The camera looks straight at the avatar, so everything in the way is close to the middle of the
 * view and nearer than the avatar. Those pixels are left out, in a dotted pattern near the rim.
 */
export class SeeThrough {
  private readonly depth = { value: 0 };
  private readonly radius = { value: OUTDOORS_M };

  /** Make a material open up. All of them share one hole. */
  apply(material: THREE.Material): void {
    material.onBeforeCompile = (shader) => {
      shader.uniforms.holeDepth = this.depth;
      shader.uniforms.holeRadius = this.radius;
      shader.vertexShader = shader.vertexShader
        .replace("#include <common>", "#include <common>\nvarying float vHeight;")
        .replace(
          "#include <project_vertex>",
          `#include <project_vertex>
          vec4 inWorld = vec4(transformed, 1.0);
          #ifdef USE_INSTANCING
            inWorld = instanceMatrix * inWorld;
          #endif
          vHeight = (modelMatrix * inWorld).y;`,
        );
      shader.fragmentShader = shader.fragmentShader
        .replace(
          "#include <common>",
          "#include <common>\nvarying float vHeight;\nuniform float holeDepth;\nuniform float holeRadius;",
        )
        .replace(
          "#include <clipping_planes_fragment>",
          `#include <clipping_planes_fragment>
          if (vHeight > ${FOOT_M.toFixed(2)} && vViewPosition.z < holeDepth) {
            float inside = 1.25 - length(vViewPosition.xy) / holeRadius;
            inside = max(inside, (${CLOSE_M.toFixed(2)} - vViewPosition.z) * 0.5);
            vec2 dot4 = mod(floor(gl_FragCoord.xy), 4.0);
            float step16 = mod(dot4.x * 5.0 + dot4.y * 7.0 + dot4.x * dot4.y * 2.0, 16.0) / 16.0;
            if (inside * 4.0 > step16 + 0.02) discard;
          }`,
        );
    };
    material.customProgramCacheKey = () => "see-through";
  }

  /** Call on every frame, with the distance from the camera to the avatar. */
  update(distance: number, indoors: boolean): void {
    this.depth.value = distance - STOP_SHORT_M;
    this.radius.value = indoors ? INDOORS_M : OUTDOORS_M;
  }
}
