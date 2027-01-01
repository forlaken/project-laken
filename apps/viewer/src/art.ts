/**
 * The textured view of the Art phase: approved 3D models replace their placeholders, scaled to fit them, so size,
 * position and collision stay the world's. Objects without an approved model stay grey; there is no default art.
 */
import * as THREE from "three";
import { GLTFLoader } from "three/examples/jsm/loaders/GLTFLoader.js";

export interface Art {
  guide: { palette: string[]; shader: string } | null;
  models: Record<string, ArrayBuffer>;
}

const GREY = new THREE.MeshLambertMaterial({ color: "#c6c8ce" });

/** The uniform scale that fits a model's box inside a placeholder of `height` and `width`, pivot at its base centre. */
export function fitScale(size: THREE.Vector3, height: number, width: number, character: boolean): number {
  if (character) return height / Math.max(size.y, 1e-3);
  return Math.min(height / Math.max(size.y, 1e-3), width / Math.max(size.x, size.z, 1e-3));
}

type Placed = { object: THREE.Object3D; height: number; width: number; instance: { type: string } };

/** Shades the terrain, lights the scene and dresses each object; returns the model animations to advance. */
export async function dress(scene: THREE.Scene, entities: Record<string, Placed>, art: Art): Promise<THREE.AnimationMixer[]> {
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
  const mixers: THREE.AnimationMixer[] = [];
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
      const model = gltf.scene;
      const box = new THREE.Box3().setFromObject(model);
      const size = box.getSize(new THREE.Vector3());
      const character = ["hero", "npc", "creature"].includes(e.instance.type);
      const s = fitScale(size, e.height, e.width, character);
      const centre = box.getCenter(new THREE.Vector3());
      model.scale.setScalar(s);
      model.position.set(-centre.x * s, -box.min.y * s, -centre.z * s);
      e.object.remove(placeholder);
      e.object.add(model);
      const clip = gltf.animations.find((a) => /idle/i.test(a.name)) ?? gltf.animations[0];
      if (clip) {
        const mixer = new THREE.AnimationMixer(model);
        mixer.clipAction(clip).play();
        mixers.push(mixer);
      }
    } catch {
      placeholder.material = GREY;
    }
  }
  return mixers;
}
