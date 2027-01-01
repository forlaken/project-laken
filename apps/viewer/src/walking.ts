import type { Game, Shared } from "./runtime";

/** The fixed controller's settings: a tune changes these with no code written. Mirrors game.py CORE_PARAMS. */
export const CORE_DEFAULTS = {
  walk_speed: 4.5,
  run_speed: 9,
  jump_speed: 6,
  gravity: 20,
  turn_speed: 2,
  mouse_sensitivity: 1,
  camera_mode: 0, // 0 behind the player, 1 over the shoulder, 2 top-down, 3 first person
  camera_distance: 7,
  camera_height: 1.9,
  field_of_view: 60,
  can_run: 1,
  can_jump: 1,
  show_controls: 1,
};
export type CoreParams = typeof CORE_DEFAULTS;

/** Where the camera sits and looks for a mode, relative to the player's feet. */
export function cameraOffset(p: CoreParams, yaw: number, pitch: number): { eye: number[]; look: number[] } {
  const h = p.camera_height;
  const ahead = [-Math.sin(yaw), -Math.cos(yaw)];
  if (p.camera_mode === 3) return { eye: [0, h, 0], look: [ahead[0] * 10, h - Math.sin(pitch - 0.35) * 10, ahead[1] * 10] };
  if (p.camera_mode === 2) {
    const d = p.camera_distance * 2;
    return { eye: [-ahead[0] * d * 0.35, d, -ahead[1] * d * 0.35], look: [0, 0, 0] };
  }
  const d = p.camera_distance * (p.camera_mode === 1 ? 0.45 : 1);
  const back = [Math.sin(yaw) * Math.cos(pitch) * d, Math.sin(pitch) * d, Math.cos(yaw) * Math.cos(pitch) * d];
  const side = p.camera_mode === 1 ? 0.7 : 0; // shoulder: shifted to the right of the player
  const right = [Math.cos(yaw) * side, -Math.sin(yaw) * side];
  return { eye: [back[0] + right[0], back[1] + h, back[2] + right[1]], look: [right[0], h, right[1]] };
}

/**
 * The fixed default core (see runtime.ts): the player, walking on foot and the camera, with modes and settings
 * the director tunes. The player collides with buildings, props and characters (collision.ts) and the camera
 * stays in front of walls and hills. WASD move, Shift run, Space jump, mouse (click to capture) or arrow keys look around.
 */
export function walking(game: Shared, given: Partial<CoreParams> = {}): Game {
  const p: CoreParams = { ...CORE_DEFAULTS, ...given };
  const { THREE, scene, camera, spawn, input } = game;
  const body = new THREE.Mesh(new THREE.CapsuleGeometry(0.35, 1.1, 4, 8), new THREE.MeshBasicMaterial({ color: "#3b82f6" }));
  const feet = new THREE.Group();
  feet.add(body);
  body.position.y = 0.9;
  body.visible = p.camera_mode !== 3;
  feet.position.copy(spawn);
  scene.add(feet);
  if (camera instanceof THREE.PerspectiveCamera) {
    camera.fov = p.field_of_view;
    camera.updateProjectionMatrix();
  }
  const velocity = new THREE.Vector3();
  game.player = { object: feet, velocity, onGround: true, yaw: 0 };
  const keys = ["WASD move", p.can_run ? "Shift run" : "", p.can_jump ? "Space jump" : "", "click or arrows to look"];
  if (p.show_controls) game.ui.panel("controls", "Walking · " + keys.filter(Boolean).join(" · "));
  let pitch = 0.35;
  const held = (...codes: string[]) => codes.some((c) => input.down(c));
  return {
    update(dt) {
      const pl = game.player!;
      const mouse = input.mouse();
      const look = 0.003 * p.mouse_sensitivity;
      pl.yaw += (Number(held("ArrowLeft")) - Number(held("ArrowRight"))) * p.turn_speed * dt - mouse.dx * look;
      pitch = Math.min(1.2, Math.max(-0.2, pitch + (Number(held("ArrowDown")) - Number(held("ArrowUp"))) * dt + mouse.dy * look));
      if (game.mode === "walking") {
        const forward = Number(held("KeyW")) - Number(held("KeyS")), side = Number(held("KeyD")) - Number(held("KeyA"));
        const yaw = pl.yaw;
        const move = new THREE.Vector3(-Math.sin(yaw) * forward + Math.cos(yaw) * side, 0, -Math.cos(yaw) * forward - Math.sin(yaw) * side);
        const speed = p.can_run && held("ShiftLeft", "ShiftRight") ? p.run_speed : p.walk_speed;
        // Steps of at most 0.25 m, so a fast run can't jump past the middle of a crate and come out the far side.
        const steps = Math.max(1, Math.ceil((speed * dt) / 0.25));
        if (move.lengthSq() > 0) move.normalize();
        for (let i = 0; i < steps; i++) {
          feet.position.addScaledVector(move, (speed * dt) / steps);
          game.collide(feet.position, 0.35, "player");
        }
        const floor = game.floorAt(feet.position.x, feet.position.z, feet.position.y);
        velocity.y -= p.gravity * dt;
        feet.position.y += velocity.y * dt;
        pl.onGround = feet.position.y <= floor;
        if (pl.onGround) {
          feet.position.y = floor;
          velocity.y = p.can_jump && held("Space") ? p.jump_speed : 0;
        }
      }
      const { eye, look: at } = cameraOffset(p, pl.yaw, pitch);
      const target = new THREE.Vector3(feet.position.x + at[0], feet.position.y + at[1], feet.position.z + at[2]);
      camera.position.set(feet.position.x + eye[0], feet.position.y + eye[1], feet.position.z + eye[2]);
      if (p.camera_mode !== 3) {
        // in front of any wall or hill between the camera and the player
        const head = feet.position.clone().setY(feet.position.y + p.camera_height);
        const reach = Math.max(1e-3, camera.position.distanceTo(head));
        const keep = Math.max(0, game.sight(head, camera.position) * reach - 0.3) / reach;
        camera.position.lerpVectors(head, camera.position, Math.min(1, keep));
      }
      camera.lookAt(target);
    },
    state: () => ({ camera_mode: p.camera_mode }),
  };
}
