import type { Game, Shared } from "./runtime";

/**
 * The game's core until Generate writes one (see runtime.ts): walk the world on foot. WASD move, Shift run,
 * Space jump, mouse (click to capture) or arrow keys look around.
 */
export function walking(game: Shared): Game {
  const { THREE, scene, camera, heightAt, spawn, input } = game;
  const player = new THREE.Mesh(new THREE.CapsuleGeometry(0.35, 1.1, 4, 8), new THREE.MeshBasicMaterial({ color: "#3b82f6" }));
  const feet = new THREE.Group();
  feet.add(player);
  player.position.y = 0.9;
  feet.position.copy(spawn);
  scene.add(feet);
  const velocity = new THREE.Vector3();
  game.player = { object: feet, velocity, onGround: true, yaw: 0 };
  game.ui.panel("controls", "Walking · WASD move · Shift run · Space jump · click or arrows to look");
  let pitch = 0.35;
  const held = (...codes: string[]) => codes.some((c) => input.down(c));
  return {
    update(dt) {
      const p = game.player!;
      const mouse = input.mouse();
      p.yaw += (Number(held("ArrowLeft")) - Number(held("ArrowRight"))) * 2 * dt - mouse.dx * 0.003;
      pitch = Math.min(1.2, Math.max(-0.2, pitch + (Number(held("ArrowDown")) - Number(held("ArrowUp"))) * dt + mouse.dy * 0.003));
      if (game.mode === "walking") {
        const forward = Number(held("KeyW")) - Number(held("KeyS")), side = Number(held("KeyD")) - Number(held("KeyA"));
        const yaw = p.yaw;
        const move = new THREE.Vector3(-Math.sin(yaw) * forward + Math.cos(yaw) * side, 0, -Math.cos(yaw) * forward - Math.sin(yaw) * side);
        if (move.lengthSq() > 0) feet.position.addScaledVector(move.normalize(), (held("ShiftLeft", "ShiftRight") ? 9 : 4.5) * dt);
        const floor = heightAt(feet.position.x, feet.position.z);
        velocity.y -= 20 * dt;
        feet.position.y += velocity.y * dt;
        p.onGround = feet.position.y <= floor;
        if (p.onGround) {
          feet.position.y = floor;
          velocity.y = held("Space") ? 6 : 0;
        }
      }
      const back = new THREE.Vector3(Math.sin(p.yaw) * Math.cos(pitch), Math.sin(pitch), Math.cos(p.yaw) * Math.cos(pitch)).multiplyScalar(7);
      camera.position.copy(feet.position).add(back).add(new THREE.Vector3(0, 1.9, 0));
      camera.lookAt(feet.position.x, feet.position.y + 1.9, feet.position.z);
    },
    state: () => ({}),
  };
}
