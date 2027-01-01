/**
 * The textured view of the Art phase: approved 3D models replace their placeholders, scaled to fit them, so size,
 * position and collision stay the world's. Objects without an approved model stay grey; there is no default art.
 */
import * as THREE from "three";
import { RoomEnvironment } from "three/examples/jsm/environments/RoomEnvironment.js";
import { GLTFLoader } from "three/examples/jsm/loaders/GLTFLoader.js";

export interface Art {
  guide: { palette: string[]; shader: string } | null;
  models: Record<string, ArrayBuffer>;
  variants?: Record<string, number>; // the n-th object using a model another object already uses
}

const GREY = new THREE.MeshLambertMaterial({ color: "#c6c8ce" });

/** The uniform scale that fits a model's box inside a placeholder of `height` and `width`, pivot at its base centre. */
export function fitScale(size: THREE.Vector3, height: number, width: number, character: boolean): number {
  if (character) return height / Math.max(size.y, 1e-3);
  return Math.min(height / Math.max(size.y, 1e-3), width / Math.max(size.x, size.z, 1e-3));
}

/** How the n-th object sharing a model differs from the first: a tint and a height, so a town of one model isn't clones. */
export function variation(n: number): { tint: THREE.Color; height: number } {
  if (n <= 0) return { tint: new THREE.Color(1, 1, 1), height: 1 };
  const k = ((n * 5) % 8) - 4;
  return { tint: new THREE.Color().setHSL((n * 0.618034) % 1, 0.35, 0.82), height: 1 + (k >= 0 ? k + 1 : k) * 0.015 };
}

type Placed = { object: THREE.Object3D; height: number; width: number; instance: { type: string } };

// Generated models face +X; the world's objects face +Z.
const FACING = -Math.PI / 2;

/** The clip a character should play at `speed` m/s: idle when standing, walk, then run above 3.5 m/s. */
export function gait(speed: number, has: (name: string) => boolean): string | null {
  const want = speed < 0.3 ? "idle" : speed < 3.5 ? "walk" : "run";
  if (has(want)) return want;
  if (want === "run" && has("walk")) return "walk";
  return null;
}

/** Plays a character's idle, walk and run clips to match how fast whatever holds `model` is moving. */
function animate(model: THREE.Object3D, clips: THREE.AnimationClip[]): (dt: number) => void {
  const mixer = new THREE.AnimationMixer(model);
  if (clips.length === 1) {
    mixer.clipAction(clips[0]).play();
    return (dt) => mixer.update(dt);
  }
  const actions = new Map<string, THREE.AnimationAction>();
  for (const name of ["idle", "walk", "run"]) {
    const clip = clips.find((c) => c.name.toLowerCase().includes(name));
    if (clip) actions.set(name, mixer.clipAction(clip));
  }
  if (!actions.size) actions.set("idle", mixer.clipAction(clips[0]));
  const at = () => model.getWorldPosition(new THREE.Vector3());
  const last = at();
  let playing: THREE.AnimationAction | null = null;
  return (dt) => {
    const now = at();
    const speed = dt > 0 ? Math.hypot(now.x - last.x, now.z - last.z) / dt : 0;
    last.copy(now);
    const name = gait(speed, (n) => actions.has(n));
    const next = name ? actions.get(name)! : null;
    if (next !== playing) {
      if (next) next.reset().play();
      if (playing && next) playing.crossFadeTo(next, 0.2, false);
      else if (playing) playing.fadeOut(0.2);
      playing = next;
    }
    mixer.update(dt);
  };
}

/** Shades the terrain, lights the scene and dresses each object; returns a function that advances model animations. */
export async function dress(
  scene: THREE.Scene,
  entities: Record<string, Placed>,
  art: Art,
  renderer: THREE.WebGLRenderer,
): Promise<(dt: number) => void> {
  // Generated models use metal/roughness materials, which render dark without surroundings to reflect.
  const surroundings = new THREE.PMREMGenerator(renderer).fromScene(new RoomEnvironment(), 0.04).texture;
  scene.add(new THREE.HemisphereLight("#ffffff", "#667055", 1.2));
  const sun = new THREE.DirectionalLight("#ffffff", 1.6);
  sun.position.set(40, 80, 30);
  scene.add(sun);
  scene.traverse((o) => {
    const mesh = o as THREE.Mesh;
    const m = mesh.material as THREE.MeshBasicMaterial | undefined;
    if (mesh.isMesh && m?.type === "MeshBasicMaterial") mesh.material = new THREE.MeshLambertMaterial({ color: m.color, vertexColors: m.vertexColors });
  });
  const loader = new GLTFLoader();
  const tickers: ((dt: number) => void)[] = [];
  for (const [id, e] of Object.entries(entities)) {
    const placeholder = e.object.children[0] as THREE.Mesh | undefined;
    if (!placeholder?.isMesh) continue;
    const buffer = art.models[id];
    if (!buffer) {
      placeholder.material = GREY;
      continue;
    }
    try {
      const gltf = await loader.parseAsync(buffer.slice(0), "");
      gltf.scene.traverse((o) => {
        const m = (o as THREE.Mesh).material as THREE.MeshStandardMaterial | undefined;
        if (m?.isMeshStandardMaterial) m.envMap = surroundings;
      });
      const model = new THREE.Group().add(gltf.scene);
      gltf.scene.rotation.y = FACING;
      const box = new THREE.Box3().setFromObject(model);
      const size = box.getSize(new THREE.Vector3());
      const character = ["hero", "npc", "creature"].includes(e.instance.type);
      const s = fitScale(size, e.height, e.width, character);
      const centre = box.getCenter(new THREE.Vector3());
      const n = art.variants?.[id] ?? 0;
      const v = variation(n);
      if (n > 0)
        gltf.scene.traverse((o) => {
          const mesh = o as THREE.Mesh;
          if (!mesh.isMesh) return;
          const tinted = (m: THREE.Material) => {
            const c = m.clone() as THREE.MeshStandardMaterial;
            c.color?.multiply(v.tint);
            return c;
          };
          mesh.material = Array.isArray(mesh.material) ? mesh.material.map(tinted) : tinted(mesh.material);
        });
      model.scale.set(s, s * v.height, s);
      model.position.set(-centre.x * s, -box.min.y * s * v.height, -centre.z * s);
      e.object.remove(...e.object.children); // a building's placeholder is walls, roof and door
      e.object.add(model);
      if (gltf.animations.length) tickers.push(animate(gltf.scene, gltf.animations));
    } catch {
      placeholder.material = GREY;
    }
  }
  return (dt) => tickers.forEach((t) => t(dt));
}
