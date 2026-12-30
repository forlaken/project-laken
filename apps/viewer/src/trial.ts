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
/** A test the model writes for one request: hold `keys` from `start_speed` and expect the result. */
export interface Check {
  name: string;
  keys: (keyof MoveInput)[];
  seconds: number;
  start_speed: number;
  expect: "faster" | "slower" | "turns" | "rises";
}
const MIN_TRAVEL = 2; // metres the player must cover while holding W
const MAX_HEIGHT = 200; // metres above the ground

/** What a scenario did: metres travelled, the final state and the most it rose above the ground. */
interface Run {
  travelled: number;
  state: MoveState;
  peak: number;
}

/** Plays one scenario like the viewer does, or throws on a problem. */
function play(step: Step, ground: Ground, start: [number, number], keys: Partial<MoveInput>, seconds: number, speed = 0): Run {
  let [x, z] = start,
    y = heightAt(ground, x, z),
    fall = 0,
    travelled = 0,
    peak = 0;
  let state: MoveState = { speed, yaw: 0, vy: null };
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
    peak = Math.max(peak, y - heightAt(ground, x, z));
    if (y - heightAt(ground, x, z) > MAX_HEIGHT) throw new Error(`flew more than ${MAX_HEIGHT} m above the ground`);
  }
  return { travelled, state, peak };
}

/** Why `check` fails from the start of a run, or null when it passes. */
function failure(step: Step, ground: Ground, start: [number, number], check: Check): string | null {
  const keys = Object.fromEntries(check.keys.map((k) => [k, true]));
  const { state, peak } = play(step, ground, start, keys, check.seconds, check.start_speed);
  const ok = {
    faster: state.speed > check.start_speed + 0.5,
    slower: state.speed < check.start_speed * 0.8,
    turns: Math.abs(state.yaw) > 0.3,
    rises: peak > 0.5,
  }[check.expect];
  return ok ? null : `check "${check.name}" failed: expected ${check.expect}, ended at ${state.speed.toFixed(1)} m/s`;
}

/** Problems with generated mechanic code on this world; empty when it passes every scenario. */
export async function trial(code: string, m: Manifest, checks: Check[] = []): Promise<string[]> {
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
          const { travelled } = play(step, g, [x, z], keys, seconds);
          if (keys.forward && travelled < MIN_TRAVEL) problems.add(`${name} moved only ${travelled.toFixed(1)} m`);
          if (play(step, g, [x, z], keys, seconds).travelled !== travelled) problems.add(`${name} isn't deterministic`);
        } catch (e) {
          problems.add(`${name}: ${e}`);
        }
      }
  const ground = Object.values(groundsOf(m))[0];
  for (const check of checks) {
    try {
      const why = ground && failure(step, ground, [ground.flats[0][0], ground.flats[0][2]], check);
      if (why) problems.add(why);
    } catch (e) {
      problems.add(`check "${check.name}": ${e}`);
    }
  }
  return [...problems];
}
