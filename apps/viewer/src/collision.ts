/**
 * The fixed collision and navigation: buildings, props and characters are solid, using the same sizes as their
 * placeholders (look.ts), so a real model fitted to its placeholder later collides the same way. The player and
 * characters are pushed out of solids, stand on top of what they're above, and the camera stays in front of walls
 * and hills. Characters walk paths found on a grid of each zone's walkable ground (navGrid, findPath).
 */
import type { Entity } from "./runtime";

export interface XZ {
  x: number;
  z: number;
}
export type At = XZ & { y: number };

/** Something solid, as an upright box (hx, hz half-sizes, turned by angle) or a cylinder (round, radius hx). */
export interface Solid {
  id: string;
  at: At; // its base centre; characters' is their live position
  hx: number;
  hz: number;
  angle: number; // radians about +Y
  height: number;
  round: boolean;
  moves: boolean; // a character: not part of the walkable grid, and never stood on
  active?: () => boolean; // e.g. a character who has left the world isn't solid
}

const STEP = 0.4; // metres: higher than this blocks; lower is stepped onto

/** The solid things among `entities`: buildings, landmarks and props, and the characters. Items and areas aren't. */
export function solidsOf(entities: Record<string, Entity>): Solid[] {
  return Object.values(entities).flatMap((e): Solid[] => {
    const t = e.instance.type;
    if (t === "hero" || t === "area" || t === "item" || !e.width) return [];
    const moves = t === "npc" || t === "creature";
    const round = moves || e.instance.placeholder === "capsule";
    const o = e.object;
    return [{ id: e.instance.id, at: o.position, hx: e.width / 2, hz: e.width / 2, angle: o.rotation.y, height: e.height, round, moves, active: moves ? () => o.visible : undefined }];
  });
}

/** `p` in `s`'s own frame (its centre at 0, its sides along the axes). */
function local(s: Solid, x: number, z: number): XZ {
  const dx = x - s.at.x, dz = z - s.at.z, c = Math.cos(s.angle), n = Math.sin(s.angle);
  return { x: dx * c - dz * n, z: dx * n + dz * c };
}
function world(s: Solid, l: XZ): XZ {
  const c = Math.cos(s.angle), n = Math.sin(s.angle);
  return { x: s.at.x + l.x * c + l.z * n, z: s.at.z - l.x * n + l.z * c };
}

/** Whether (x, z) is on `s`'s footprint grown by `grow` metres. */
export function covers(s: Solid, x: number, z: number, grow = 0): boolean {
  if (s.round) return Math.hypot(x - s.at.x, z - s.at.z) < s.hx + grow;
  const l = local(s, x, z);
  return Math.abs(l.x) < s.hx + grow && Math.abs(l.z) < s.hz + grow;
}

const on = (s: Solid) => !s.active || s.active();

/**
 * Pushes `p` (a body's feet, `radius` wide and `height` tall) out of every solid it overlaps on the ground plane,
 * except `skip` (its own). What its feet are at or above (within a step) doesn't block. True if anything did.
 */
export function pushOut(p: At, radius: number, solids: Solid[], skip = "", height = 1.8): boolean {
  let hit = false;
  for (let pass = 0; pass < 2; pass++) {
    for (const s of solids) {
      if (s.id === skip || s.at === p || !on(s) || p.y >= s.at.y + s.height - STEP || p.y + height <= s.at.y) continue;
      if (s.round) {
        const dx = p.x - s.at.x, dz = p.z - s.at.z, d = Math.hypot(dx, dz), min = s.hx + radius;
        if (d >= min) continue;
        const [nx, nz] = d > 1e-6 ? [dx / d, dz / d] : [1, 0];
        p.x = s.at.x + nx * min;
        p.z = s.at.z + nz * min;
        hit = true;
        continue;
      }
      const l = local(s, p.x, p.z);
      const cx = Math.max(-s.hx, Math.min(s.hx, l.x)), cz = Math.max(-s.hz, Math.min(s.hz, l.z));
      const dx = l.x - cx, dz = l.z - cz, d = Math.hypot(dx, dz);
      if (d >= radius) continue;
      let out: XZ;
      if (d > 1e-6) out = { x: cx + (dx / d) * radius, z: cz + (dz / d) * radius };
      else {
        // inside: leave by the nearest side
        const gx = s.hx - Math.abs(l.x), gz = s.hz - Math.abs(l.z);
        out = gx < gz ? { x: Math.sign(l.x || 1) * (s.hx + radius), z: l.z } : { x: l.x, z: Math.sign(l.z || 1) * (s.hz + radius) };
      }
      const w = world(s, out);
      p.x = w.x;
      p.z = w.z;
      hit = true;
    }
  }
  return hit;
}

/** What feet at `y` above (x, z) stand on: the ground, or the top of a building or prop they're on or just above. */
export function floorAt(x: number, z: number, y: number, solids: Solid[], ground: (x: number, z: number) => number): number {
  let floor = ground(x, z);
  for (const s of solids) {
    const top = s.at.y + s.height;
    if (!s.moves && top > floor && top <= y + STEP && covers(s, x, z)) floor = top;
  }
  return floor;
}

/**
 * How much of the line from `from` to `to` is clear of buildings, props and the ground, from 0 to 1: the camera
 * sits that far along the line from the player, so it never ends up inside a wall or a hill.
 */
export function sight(from: At, to: At, solids: Solid[], ground: (x: number, z: number) => number): number {
  let clear = 1;
  for (const s of solids) {
    if (s.moves || !on(s)) continue;
    const a = local(s, from.x, from.z), b = local(s, to.x, to.z);
    const lo = [-s.hx, s.at.y, -s.hz], hi = [s.hx, s.at.y + s.height, s.hz];
    const p = [a.x, from.y, a.z], d = [b.x - a.x, to.y - from.y, b.z - a.z];
    let t0 = 0, t1 = clear;
    for (let k = 0; k < 3 && t0 <= t1; k++) {
      if (Math.abs(d[k]) < 1e-9) {
        if (p[k] < lo[k] || p[k] > hi[k]) t0 = Infinity;
        continue;
      }
      let u = (lo[k] - p[k]) / d[k], v = (hi[k] - p[k]) / d[k];
      if (u > v) [u, v] = [v, u];
      t0 = Math.max(t0, u);
      t1 = Math.min(t1, v);
    }
    if (t0 <= t1 && t0 > 0) clear = Math.min(clear, t0);
  }
  const steps = Math.ceil(Math.hypot(to.x - from.x, to.z - from.z) / 0.5);
  for (let i = 1; i <= steps; i++) {
    const t = (i / steps) * clear;
    const x = from.x + (to.x - from.x) * t, z = from.z + (to.z - from.z) * t;
    if (from.y + (to.y - from.y) * t < ground(x, z) + 0.3) return Math.max(0, ((i - 1) / steps) * clear);
  }
  return clear;
}

/** A zone's walkable ground as a grid: blocked where buildings, props or water are, grown by a character's width. */
export interface NavGrid {
  cell: number;
  n: number; // cells per side
  half: number; // the zone's half-size
  blocked: Uint8Array;
  solids: Solid[]; // the fixed ones, for straight lines that pass the edge of an open cell
}

const AGENT = 0.4; // metres: a character's radius, by which obstacles are grown

/** The walkable grid of a zone `size` metres across, from its fixed solids and `water(x, z)`. */
export function navGrid(size: number, solids: Solid[], water: (x: number, z: number) => boolean = () => false): NavGrid {
  const n = Math.min(512, Math.ceil(size)), cell = size / n, half = size / 2;
  const blocked = new Uint8Array(n * n);
  const centre = (i: number) => -half + (i + 0.5) * cell;
  for (let j = 0; j < n; j++) for (let i = 0; i < n; i++) if (water(centre(i), centre(j))) blocked[j * n + i] = 1;
  for (const s of solids) {
    if (s.moves) continue;
    const r = Math.hypot(s.hx, s.hz) + AGENT;
    const [i0, i1] = [Math.floor((s.at.x - r + half) / cell), Math.floor((s.at.x + r + half) / cell)];
    const [j0, j1] = [Math.floor((s.at.z - r + half) / cell), Math.floor((s.at.z + r + half) / cell)];
    for (let j = Math.max(0, j0); j <= Math.min(n - 1, j1); j++)
      for (let i = Math.max(0, i0); i <= Math.min(n - 1, i1); i++) if (covers(s, centre(i), centre(j), AGENT)) blocked[j * n + i] = 1;
  }
  return { cell, n, half, blocked, solids: solids.filter((s) => !s.moves) };
}

const cellOf = (g: NavGrid, p: XZ) => {
  const i = Math.max(0, Math.min(g.n - 1, Math.floor((p.x + g.half) / g.cell)));
  const j = Math.max(0, Math.min(g.n - 1, Math.floor((p.z + g.half) / g.cell)));
  return j * g.n + i;
};
const centreOf = (g: NavGrid, c: number): XZ => ({ x: -g.half + ((c % g.n) + 0.5) * g.cell, z: -g.half + (Math.floor(c / g.n) + 0.5) * g.cell });

/** The open cell nearest `c` (itself if open), searching outwards a few metres; -1 if there's none. */
function nearestOpen(g: NavGrid, c: number): number {
  if (!g.blocked[c]) return c;
  const ci = c % g.n, cj = Math.floor(c / g.n), reach = Math.ceil(12 / g.cell);
  let best = -1, bestD = Infinity;
  for (let j = Math.max(0, cj - reach); j <= Math.min(g.n - 1, cj + reach); j++)
    for (let i = Math.max(0, ci - reach); i <= Math.min(g.n - 1, ci + reach); i++) {
      const d = (i - ci) ** 2 + (j - cj) ** 2;
      if (d < bestD && !g.blocked[j * g.n + i]) [best, bestD] = [j * g.n + i, d];
    }
  return best;
}

/** Whether a character can walk straight from a to b: every grid cell on the way is open, and no solid is nearer
 * the line than a character's width (a cell can be open while a solid covers its edge). */
export function clearLine(g: NavGrid, a: XZ, b: XZ): boolean {
  const steps = Math.ceil(Math.hypot(b.x - a.x, b.z - a.z) / (g.cell / 4));
  const near = g.solids.filter((s) => {
    const r = Math.hypot(s.hx, s.hz) + AGENT;
    return s.at.x + r > Math.min(a.x, b.x) && s.at.x - r < Math.max(a.x, b.x) && s.at.z + r > Math.min(a.z, b.z) && s.at.z - r < Math.max(a.z, b.z);
  });
  for (let k = 0; k <= steps; k++) {
    const t = steps ? k / steps : 0;
    const p = { x: a.x + (b.x - a.x) * t, z: a.z + (b.z - a.z) * t };
    if (g.blocked[cellOf(g, p)]) return false;
    if (k && k < steps && near.some((s) => covers(s, p.x, p.z, AGENT - 0.05))) return false;
  }
  return true;
}

const MAX_EXPANDED = 60_000; // cells A* looks at before giving up

/**
 * Waypoints from `from` to `to` around buildings, props and water, ending at `to` or, when that's inside
 * something, at the nearest walkable spot. A straight line when nothing is in the way, or when no path exists.
 */
export function findPath(g: NavGrid, from: XZ, to: XZ): XZ[] {
  const goal = nearestOpen(g, cellOf(g, to));
  if (goal < 0) return [to];
  const end = g.blocked[cellOf(g, to)] ? centreOf(g, goal) : { x: to.x, z: to.z };
  if (clearLine(g, from, end)) return [end];
  const start = nearestOpen(g, cellOf(g, from));
  if (start < 0 || start === goal) return [end];
  const cost = new Map<number, number>([[start, 0]]);
  const came = new Map<number, number>();
  const heap: [number, number][] = [];
  const gx = goal % g.n, gz = Math.floor(goal / g.n);
  const guess = (c: number) => {
    const dx = Math.abs((c % g.n) - gx), dz = Math.abs(Math.floor(c / g.n) - gz);
    return Math.max(dx, dz) + (Math.SQRT2 - 1) * Math.min(dx, dz);
  };
  const push = (item: [number, number]) => {
    heap.push(item);
    for (let i = heap.length - 1; i > 0; ) {
      const up = (i - 1) >> 1;
      if (heap[up][0] <= heap[i][0]) break;
      [heap[up], heap[i]] = [heap[i], heap[up]];
      i = up;
    }
  };
  const pop = () => {
    const top = heap[0], last = heap.pop()!;
    if (heap.length) {
      heap[0] = last;
      for (let i = 0; ; ) {
        const l = 2 * i + 1, r = l + 1;
        let m = i;
        if (l < heap.length && heap[l][0] < heap[m][0]) m = l;
        if (r < heap.length && heap[r][0] < heap[m][0]) m = r;
        if (m === i) break;
        [heap[m], heap[i]] = [heap[i], heap[m]];
        i = m;
      }
    }
    return top;
  };
  push([guess(start), start]);
  let expanded = 0;
  while (heap.length && expanded++ < MAX_EXPANDED) {
    const [, c] = pop();
    if (c === goal) break;
    const ci = c % g.n, cj = Math.floor(c / g.n), base = cost.get(c)!;
    for (let dj = -1; dj <= 1; dj++)
      for (let di = -1; di <= 1; di++) {
        const i = ci + di, j = cj + dj;
        if ((!di && !dj) || i < 0 || j < 0 || i >= g.n || j >= g.n) continue;
        const next = j * g.n + i;
        if (g.blocked[next] || (di && dj && (g.blocked[cj * g.n + i] || g.blocked[j * g.n + ci]))) continue; // no cutting corners
        const c2 = base + (di && dj ? Math.SQRT2 : 1);
        if (c2 >= (cost.get(next) ?? Infinity)) continue;
        cost.set(next, c2);
        came.set(next, c);
        push([c2 + guess(next), next]);
      }
  }
  if (!came.has(goal) && goal !== start) return [end];
  const cells: XZ[] = [];
  for (let c = goal; c !== start; c = came.get(c)!) cells.push(centreOf(g, c));
  cells.reverse();
  cells[cells.length - 1] = end;
  // keep only the turns: skip every waypoint the one before can see past
  const path: XZ[] = [];
  let here: XZ = from;
  for (let k = 0; k < cells.length; ) {
    let far = k;
    while (far + 1 < cells.length && clearLine(g, here, cells[far + 1])) far++;
    path.push(cells[far]);
    here = cells[far];
    k = far + 1;
  }
  return path;
}
