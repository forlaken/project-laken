/**
 * Runs AI-generated mechanic code in a QuickJS interpreter compiled to WebAssembly. The code gets no
 * host functions (no DOM, network, storage or timers), a memory cap and a per-call time limit, so it can
 * only compute the next movement state. The viewer and the worker's trial both load mechanics through here.
 *
 * A generated mechanic is plain JavaScript defining `step(state, input, world)`, which returns the next state:
 * - state: { speed, yaw, vy, ...anything else it wants to keep }. The runtime moves the player `speed` metres
 *   per second along `yaw` (0 faces -Z) and `vy` metres per second upward; `vy: null` means normal gravity.
 * - input: { forward, back, left, right, jump, run } booleans.
 * - world: { dt, slope, grounded, height }: seconds this frame, ground steepness along `yaw` (positive is
 *   downhill), whether the player stands on ground, and metres above the ground.
 */
import { getQuickJS, shouldInterruptAfterDeadline } from "quickjs-emscripten";

/** Normal gravity, used while a mechanic returns `vy: null`: jump speed and pull, in metres per second (squared). */
export const JUMP = 7;
export const GRAVITY = -20;

export interface MoveState {
  speed: number;
  yaw: number;
  vy: number | null;
  [key: string]: unknown;
}
export interface MoveInput {
  forward: boolean;
  back: boolean;
  left: boolean;
  right: boolean;
  jump: boolean;
  run: boolean;
}
export interface MoveWorld {
  dt: number;
  slope: number;
  grounded: boolean;
  height: number;
}
export type Step = (state: MoveState, input: MoveInput, world: MoveWorld) => MoveState;

const MEMORY_BYTES = 8 * 1024 * 1024;
const CALL_MS = 20;
const LOAD_MS = 1000; // evaluating the code once, which can be slow on a cold interpreter
const MAX_SPEED = 40; // metres per second, either direction
const MAX_VY = 60;

const clamp = (n: number, limit: number) => Math.min(limit, Math.max(-limit, n));

/** Loads generated mechanic code; throws if it fails to evaluate or doesn't define `step`. */
export async function loadMechanic(code: string): Promise<Step> {
  const vm = (await getQuickJS()).newContext();
  vm.runtime.setMemoryLimit(MEMORY_BYTES);
  const run = (js: string, ms = CALL_MS): unknown => {
    vm.runtime.setInterruptHandler(shouldInterruptAfterDeadline(Date.now() + ms));
    const handle = vm.unwrapResult(vm.evalCode(js));
    try {
      return vm.dump(handle);
    } finally {
      handle.dispose();
    }
  };
  run(code, LOAD_MS);
  if (run("typeof step") !== "function") throw new Error("the code doesn't define a step function");
  return (state, input, world) => {
    const next = JSON.parse(String(run(`JSON.stringify(step(${JSON.stringify([state, input, world]).slice(1, -1)}))`)));
    if (!Number.isFinite(next?.speed) || !Number.isFinite(next?.yaw))
      throw new Error("step must return finite speed and yaw");
    if (next.vy != null && !Number.isFinite(next.vy)) throw new Error("step must return a finite vy or null");
    return {
      ...next,
      speed: clamp(next.speed, MAX_SPEED),
      vy: next.vy == null ? null : clamp(next.vy, MAX_VY),
    };
  };
}
