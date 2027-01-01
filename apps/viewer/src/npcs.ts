/**
 * The fixed NPC system: characters with a behavior (world data, see Behavior in schema.py) stand, wander, walk
 * routes or follow the player, by a daily schedule on the game clock, and change once quest or dialogue flags
 * are set. They stop and face the player who comes close or talks to them, and say a short line in passing.
 * They walk paths around buildings, props and water (collision.ts) and don't walk through anyone.
 */
import * as THREE from "three";
import type { Behavior, Routine } from "./manifest";
import type { Shared, Ui } from "./runtime";

export const START_HOUR = 9;
const STOP = 2.2; // metres: stop for a nearby player
const SAY = 4;
const SAY_EVERY = 20; // seconds, per character

export type Doing = Routine & { line?: string; hidden?: boolean };

/** What a character does at `hour` with `flags` set: the last matching reaction, else its schedule, else its base. */
export function doing(b: Behavior, hour: number, flags: string[]): Doing {
  const reaction = (b.reactions ?? []).filter((r) => r.requires.every((f) => flags.includes(f))).at(-1);
  if (reaction) return reaction;
  const day = [...(b.schedule ?? [])].sort((x, y) => x.from_hour - y.from_hour);
  return day.filter((s) => s.from_hour <= hour).at(-1) ?? day.at(-1) ?? b; // before the first entry: yesterday's last
}

/** The game-clock hour after `seconds` of play, with a game day lasting `dayMinutes`. */
export function hourAt(seconds: number, dayMinutes: number): number {
  return (START_HOUR + (seconds / 60 / dayMinutes) * 24) % 24;
}

/** Moves `from` toward `to` on the ground plane by at most `step`; true once it's there. */
export function walk(from: THREE.Vector3, to: THREE.Vector3, step: number): boolean {
  const dx = to.x - from.x, dz = to.z - from.z;
  const d = Math.hypot(dx, dz);
  if (d <= step || d < 0.3) return true;
  from.x += (dx / d) * step;
  from.z += (dz / d) * step;
  return false;
}

interface Npc {
  id: string;
  name: string;
  b: Behavior;
  object: THREE.Object3D;
  home: THREE.Vector3;
  plan: string; // what `doing` returned last, to restart its routine when that changes
  target: THREE.Vector3 | null;
  path: THREE.Vector3[]; // waypoints to target
  pathTo: THREE.Vector3 | null; // the target the path was found for
  stuck: number; // seconds without getting anywhere
  wait: number;
  leg: number;
  said: number;
}

export function startNpcs(game: Shared, ui: Ui, flags: () => string[], talking: () => string | null, dayMinutes = 10) {
  const npcs: Npc[] = Object.values(game.entities)
    .filter((e) => e.instance.behavior && (e.instance.type === "npc" || e.instance.type === "creature"))
    .map((e) => ({ id: e.instance.id, name: e.instance.name, b: e.instance.behavior!, object: e.object, home: e.object.position.clone(), plan: "", target: null, path: [], pathTo: null, stuck: 0, wait: 0, leg: 0, said: -SAY_EVERY }));
  const timed = npcs.some((n) => n.b.schedule?.length);
  const where = (id: string | null | undefined, n: Npc) => game.entities[id ?? ""]?.object.position ?? n.home;
  let clock = 0;
  let hour = START_HOUR;

  /** One step along a path to `goal`; true once there. */
  const go = (n: Npc, goal: THREE.Vector3, step: number, dt: number): boolean => {
    const pos = n.object.position;
    if (!n.pathTo || n.pathTo.distanceToSquared(goal) > 1) [n.path, n.pathTo] = [game.findPath(pos, goal), goal.clone()];
    while (n.path.length && Math.hypot(n.path[0].x - pos.x, n.path[0].z - pos.z) < 0.3) n.path.shift();
    const next = n.path[0];
    if (!next) return true;
    const [x, z] = [pos.x, pos.z];
    if (walk(pos, next, step)) [pos.x, pos.z] = [next.x, next.z];
    game.collide(pos, 0.35, n.id);
    n.object.rotation.y = Math.atan2(next.x - x, next.z - z);
    n.stuck = Math.hypot(pos.x - x, pos.z - z) < step * 0.2 ? n.stuck + dt : 0;
    return false;
  };

  const act = (n: Npc, dt: number, player: THREE.Vector3 | undefined) => {
    const now = doing(n.b, hour, flags());
    const plan = JSON.stringify(now);
    if (plan !== n.plan) [n.plan, n.target, n.wait, n.leg] = [plan, null, 0, 0];
    n.object.visible = !now.hidden;
    if (now.hidden) return;
    const near = player ? n.object.position.distanceTo(player) : Infinity;
    const line = now.line || (n.b.lines?.length ? n.b.lines[Math.floor(Math.random() * n.b.lines.length)] : "");
    if (line && near < SAY && clock - n.said > SAY_EVERY && talking() !== n.id) {
      n.said = clock;
      ui.toast(`${n.name}: ${line}`);
    }
    const face = (p: THREE.Vector3) => (n.object.rotation.y = Math.atan2(p.x - n.object.position.x, p.z - n.object.position.z));
    const activity = now.activity ?? "idle";
    if (player && (talking() === n.id || (near < STOP && activity !== "follow"))) return face(player);
    const base = where(now.at, n);
    if (activity === "idle") n.target = base;
    if (activity === "follow") n.target = player && near > 3 ? player : null;
    if (activity === "patrol") n.target = where(now.route?.[n.leg % (now.route?.length || 1)], n);
    if (activity === "wander" && !n.target && (n.wait -= dt) <= 0) {
      const a = Math.random() * Math.PI * 2, r = Math.sqrt(Math.random()) * (n.b.radius ?? 6);
      const edge = game.zone.terrain.size / 2 - 2; // stay on the map
      const x = THREE.MathUtils.clamp(base.x + Math.cos(a) * r, -edge, edge), z = THREE.MathUtils.clamp(base.z + Math.sin(a) * r, -edge, edge);
      n.target = new THREE.Vector3(x, base.y, z);
    }
    if (!n.target) return;
    const speed = (n.b.speed ?? 1.4) * (activity === "follow" && near > 8 ? 2.5 : 1);
    const there = go(n, n.target, speed * dt, dt);
    const blocked = n.stuck > 2; // e.g. a crowd in the way: give up on this leg, or find a new path
    if (blocked) [n.stuck, n.pathTo] = [0, null];
    if (there || blocked) {
      if (activity === "patrol") n.leg++;
      else if (activity === "wander") [n.target, n.wait] = [null, 2 + Math.random() * 4];
    }
    n.object.position.y = game.heightAt(n.object.position.x, n.object.position.z);
  };

  return {
    get hour() {
      return hour;
    },
    update(dt: number) {
      clock += dt;
      hour = hourAt(clock, dayMinutes);
      const player = game.player?.object.position;
      for (const n of npcs) act(n, dt, player);
      if (timed) ui.panel("clock", `${String(Math.floor(hour)).padStart(2, "0")}:${String(Math.floor((hour % 1) * 60)).padStart(2, "0")}`);
    },
    state: () => ({ hour: Math.round(hour * 10) / 10, at: Object.fromEntries(npcs.map((n) => [n.id, [n.object.position.x, n.object.position.z].map((v) => Math.round(v * 10) / 10)])) }),
  };
}
