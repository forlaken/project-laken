import type { Game, GameContext } from "./runtime";

/**
 * The game until Generate writes one (see runtime.ts): walk the world on foot. WASD move, Shift run,
 * Space jump, mouse (click to capture) or arrow keys look around.
 */
export function walking({ THREE, scene, camera, canvas, hud, heightAt, spawn }: GameContext): Game {
  const player = new THREE.Mesh(new THREE.CapsuleGeometry(0.35, 1.1, 4, 8), new THREE.MeshBasicMaterial({ color: "#3b82f6" }));
  player.position.set(spawn.x, spawn.y + 0.9, spawn.z);
  scene.add(player);
  hud.innerHTML = '<div style="position:fixed;top:12px;left:12px;font-size:13px">Walking · WASD move · Shift run · Space jump · click or arrows to look</div>';
  const keys = new Set<string>();
  addEventListener("keydown", (e) => keys.add(e.code));
  addEventListener("keyup", (e) => keys.delete(e.code));
  canvas.addEventListener("click", () => canvas.requestPointerLock());
  let yaw = 0, pitch = 0.35, vy = 0;
  addEventListener("mousemove", (e) => {
    if (document.pointerLockElement !== canvas) return;
    yaw -= e.movementX * 0.003;
    pitch = Math.min(1.2, Math.max(-0.2, pitch + e.movementY * 0.003));
  });
  const held = (...codes: string[]) => codes.some((c) => keys.has(c));
  return {
    update(dt) {
      yaw += (Number(held("ArrowLeft")) - Number(held("ArrowRight"))) * 2 * dt;
      pitch = Math.min(1.2, Math.max(-0.2, pitch + (Number(held("ArrowDown")) - Number(held("ArrowUp"))) * dt));
      const forward = Number(held("KeyW")) - Number(held("KeyS")), side = Number(held("KeyD")) - Number(held("KeyA"));
      const move = new THREE.Vector3(-Math.sin(yaw) * forward + Math.cos(yaw) * side, 0, -Math.cos(yaw) * forward - Math.sin(yaw) * side);
      if (move.lengthSq() > 0) player.position.addScaledVector(move.normalize(), (held("ShiftLeft", "ShiftRight") ? 9 : 4.5) * dt);
      const floor = heightAt(player.position.x, player.position.z) + 0.9;
      vy -= 20 * dt;
      player.position.y += vy * dt;
      if (player.position.y <= floor) {
        player.position.y = floor;
        vy = held("Space") ? 6 : 0;
      }
      const back = new THREE.Vector3(Math.sin(yaw) * Math.cos(pitch), Math.sin(pitch), Math.cos(yaw) * Math.cos(pitch)).multiplyScalar(7);
      camera.position.copy(player.position).add(back).add(new THREE.Vector3(0, 1, 0));
      camera.lookAt(player.position.x, player.position.y + 1, player.position.z);
    },
    state: () => ({ player: player.position.toArray().map((v) => Math.round(v * 100) / 100) }),
  };
}
