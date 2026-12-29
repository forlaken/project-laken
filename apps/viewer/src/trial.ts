/**
 * Trial runs for generated mechanics, run headless in the generation worker (see trial.mjs). A scripted
 * player drives the mechanic from every spawn and area on the world's real terrain; the problems found go
 * back to the model that wrote the code.
 */
import type { Manifest } from "./manifest";
import { GRAVITY, JUMP, loadMechanic, type MoveInput, type MoveState, type Step } from "./sandbox.ts";
import { groundsOf, heightAt, type Ground } from "./terrain.ts";

const DT = 1 / 30;
const NONE: MoveInput = {
  forward: false,
  back: false,
  left: false,
  right: false,
  jump: false,
  run: false,
};
// Each scenario holds some keys for a number of seconds.
const SCENARIOS: [string, Partial<MoveInput>, number][] = [
  ["standing still", {}, 3],
  ["holding W", { forward: true }, 5],
  ["holding W and A", { forward: true, left: true }, 3],
  ["holding W and Space", { forward: true, jump: true }, 3],
  ["holding S", { back: true }, 3],
];
const MIN_TRAVEL = 2; // metres the player must cover while holding W
const MAX_HEIGHT = 200; // metres above the ground

/** Plays one scenario like the viewer does; returns the distance travelled, or throws on a problem. */
function play(step: Step, ground: Ground, start: [number, number], keys: Partial<MoveInput>, seconds: number): number {
  let [x, z] = start,
    y = heightAt(ground, x, z),
    fall = 0,
    travelled = 0;
  let state: MoveState = { speed: 0, yaw: 0, vy: null };
  for (let t = 0; t < seconds; t += DT) {
    const floor = heightAt(ground, x, z);
    const ahead = heightAt(ground, x - Math.sin(state.yaw), z - Math.cos(state.yaw));
    state = step(
      state,
      { ...NONE, ...keys },
      {
        dt: DT,
        slope: floor - ahead,
        grounded: y <= floor + 0.05,
        height: y - floor,
      },
    );
    const dx = -Math.sin(state.yaw) * state.speed * DT,
      dz = -Math.cos(state.yaw) * state.speed * DT;
    x += dx;
    z += dz;
    travelled += Math.hypot(dx, dz);
    // Vertical motion as in Player: normal gravity and jumping unless the mechanic sets vy.
    fall = y <= floor + 0.05 ? (keys.jump ? JUMP : -1) : fall + GRAVITY * DT;
    if (state.vy != null) fall = state.vy;
    y = Math.max(heightAt(ground, x, z), y + fall * DT);
    if (y - heightAt(ground, x, z) > MAX_HEIGHT) throw new Error(`flew more than ${MAX_HEIGHT} m above the ground`);
  }
  return travelled;
}

/** Problems with generated mechanic code on this world; empty when it passes every scenario. */
export async function trial(code: string, m: Manifest): Promise<string[]> {
  let step: Step;
  try {
    step = await loadMechanic(code);
  } catch (e) {
    return [`loading the code failed: ${e}`];
  }
  const problems = new Set<string>();
  for (const g of Object.values(groundsOf(m)))
    for (const [x, , z] of g.flats)
      for (const [name, keys, seconds] of SCENARIOS) {
        try {
          const travelled = play(step, g, [x, z], keys, seconds);
          if (keys.forward && travelled < MIN_TRAVEL) problems.add(`${name} moved only ${travelled.toFixed(1)} m`);
          if (play(step, g, [x, z], keys, seconds) !== travelled) problems.add(`${name} isn't deterministic`);
        } catch (e) {
          problems.add(`${name}: ${e}`);
        }
      }
  return [...problems];
}
