/**
 * Mechanic tuning: simulates each catalog mechanic on a world's real terrain with a scripted rider and
 * nudges its settings until the ride is playable. Runs headless in the generation worker (see tune.mjs),
 * using the same mechanic and terrain code the viewer plays.
 */
import type { Manifest, Mechanic, Point } from "./manifest";
import { ride, TOP_SPEED } from "./mechanics.ts";
import { groundsOf, heightAt, type Ground } from "./terrain.ts";

const DT = 1 / 30;
const SECONDS = 30;
const MIN_AVG = 5; // metres per second: slower than this and riding feels stuck
const MAX_TOP = 25; // metres per second: faster than this and the camera can't keep up
const OFFSETS: [number, number][] = [[0, 0], [60, 0], [-60, 0], [0, 60], [0, -60]]; // runs around each start

/** How a mechanic rode on a world, in metres per second. */
export interface Tested {
  avg_speed: number;
  top_speed: number;
}

/** The heading (yaw 0 faces -Z) that points straight downhill at (x, z). */
function fallLine(ground: Ground, x: number, z: number): number {
  const dx = heightAt(ground, x + 0.5, z) - heightAt(ground, x - 0.5, z);
  const dz = heightAt(ground, x, z + 0.5) - heightAt(ground, x, z - 0.5);
  return Math.atan2(dx, dz);
}

/** One ride from `start`: the rider keeps pointing down the fall line and never pushes or brakes. */
function run(board: Mechanic, ground: Ground, [x, , z]: Point): Tested {
  let speed = 0, top = 0, distance = 0;
  for (let t = 0; t < SECONDS; t += DT) {
    const yaw = fallLine(ground, x, z);
    speed = ride(board, ground, x, z, yaw, speed, { push: false, brake: false }, DT);
    x -= Math.sin(yaw) * speed * DT;
    z -= Math.cos(yaw) * speed * DT;
    top = Math.max(top, speed);
    distance += speed * DT;
  }
  return { avg_speed: distance / SECONDS, top_speed: top };
}

/** Rides from every spawn and area, and around them on the map: the mean average speed and the highest top speed. */
function measure(board: Mechanic, m: Manifest): Tested {
  const rides = Object.values(groundsOf(m)).flatMap((g) => {
    const onMap = (x: number, z: number) => Math.max(Math.abs(x), Math.abs(z)) <= g.terrain.size / 2;
    const starts = g.flats.flatMap(([x, y, z]) =>
      OFFSETS.map(([dx, dz]): Point => [x + dx, y, z + dz]).filter((p, i) => i === 0 || onMap(p[0], p[2])),
    );
    return starts.map((start) => run(board, g, start));
  });
  return {
    avg_speed: rides.reduce((s, r) => s + r.avg_speed, 0) / rides.length,
    top_speed: Math.max(...rides.map((r) => r.top_speed)),
  };
}

/** A board tuned for this world: grip lowered until riding doesn't stall, then top speed capped. */
export function tuneBoard(board: Mechanic, m: Manifest): Mechanic & { tested: Tested } {
  let tuned = { ...board };
  for (let i = 0; i < 6 && measure(tuned, m).avg_speed < MIN_AVG; i++) tuned.grip /= 2;
  if (measure(tuned, m).top_speed > MAX_TOP) tuned.speed = MAX_TOP / TOP_SPEED;
  const round = (n: number) => Math.round(n * 100) / 100;
  const tested = measure(tuned, m);
  tuned = { ...tuned, speed: round(tuned.speed), grip: round(tuned.grip) };
  return { ...tuned, tested: { avg_speed: round(tested.avg_speed), top_speed: round(tested.top_speed) } };
}

/** The manifest's mechanics, with every catalog mechanic tuned; others are returned unchanged. */
export function tuneMechanics(m: Manifest): Mechanic[] {
  return (m.mechanics ?? []).map((mech) => (mech.kind === "board" ? tuneBoard(mech, m) : mech));
}
