/**
 * The runtime's mechanic catalog: gameplay written by hand, which worlds pick and tune through their
 * manifest's `mechanics` but never extend. Keep in sync with `MechanicKind` in the agent's world schema.
 *
 * - board: riding a board or skis. Gravity pulls the rider down the slope along the board, steering
 *   carves, grip and braking slow it, and pushing gets it going on the flat.
 */
import type { Mechanic } from "./manifest";
import { heightAt, type Ground } from "./terrain.ts"; // .ts so the worker can run it in Node

const GRAVITY = 9.8;
export const TOP_SPEED = 20; // metres per second at speed 1
const PUSH = 3; // metres per second² when pushing off
const PUSH_UNTIL = 4; // pushing only helps below this speed
const BRAKE = 10; // metres per second²

/** Rider input for one frame. */
export interface BoardInput {
  brake: boolean;
  push: boolean;
}

/** How steep the ground is along the travel direction (yaw 0 travels toward -Z); positive is downhill. */
function downhill(ground: Ground, x: number, z: number, yaw: number): number {
  const d = 0.5;
  const ahead = heightAt(ground, x - Math.sin(yaw) * d, z - Math.cos(yaw) * d);
  const behind = heightAt(ground, x + Math.sin(yaw) * d, z + Math.cos(yaw) * d);
  return (behind - ahead) / (2 * d);
}

/** The board's speed after one frame, given its current speed and where it points. */
export function ride(board: Mechanic, ground: Ground, x: number, z: number, yaw: number, speed: number, input: BoardInput, dt: number): number {
  const slope = downhill(ground, x, z, yaw);
  const pull = (GRAVITY * slope) / Math.hypot(1, slope);
  const drag = (0.02 + 0.3 * board.grip) * speed + (input.brake ? BRAKE : 0);
  const push = input.push && speed < PUSH_UNTIL ? PUSH : 0;
  return Math.min(Math.max(speed + (pull + push - drag) * dt, 0), TOP_SPEED * board.speed);
}
