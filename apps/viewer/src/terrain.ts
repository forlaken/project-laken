/** Deterministic terrain: the same zone settings always give the same ground. */
import * as THREE from "three";
import { lookOf } from "./look.ts";
import type { Feature, Look, Manifest, Point, Terrain, XZ } from "./manifest";

const SEGMENTS = 128; // grid cells per side of the terrain mesh
const FEATURE = 48; // metres between the largest hills
const OCTAVES = 5;
const FLAT_RADIUS = 40; // metres over which ground eases from gentle (at a flat spot) to full relief

/** A zone's terrain, its landforms and colours, and the spots (spawn, area centres) where the hills are kept gentle. */
export interface Ground {
  terrain: Terrain;
  flats: Point[];
  features: Feature[];
  look: Look;
  levels: number[]; // per feature: a plateau's flat top or a lake's water surface, in metres; 0 for the rest
}

/** A stable pseudo-random number in [0, 1) for one lattice point. */
function hash(seed: number, x: number, z: number): number {
  let h = Math.imul(x, 374761393) + Math.imul(z, 668265263) + Math.imul(seed, 2246822519);
  h = Math.imul(h ^ (h >>> 13), 1274126177);
  return ((h ^ (h >>> 16)) >>> 0) / 4294967296;
}

/** Smoothly interpolated lattice noise in [0, 1). */
function noise(seed: number, x: number, z: number): number {
  const xi = Math.floor(x), zi = Math.floor(z);
  const fx = x - xi, fz = z - zi;
  const sx = fx * fx * (3 - 2 * fx), sz = fz * fz * (3 - 2 * fz);
  const a = hash(seed, xi, zi), b = hash(seed, xi + 1, zi);
  const c = hash(seed, xi, zi + 1), d = hash(seed, xi + 1, zi + 1);
  return a + (b - a) * sx + (c - a) * sz + (a - b - c + d) * sx * sz;
}

const smooth = (t: number) => t * t * (3 - 2 * t);

/** Distance from (x, z) to the segment a–b. */
function toSegment(x: number, z: number, a: XZ, b: XZ): number {
  const dx = b.x - a.x, dz = b.z - a.z;
  const t = Math.max(0, Math.min(1, ((x - a.x) * dx + (z - a.z) * dz) / (dx * dx + dz * dz || 1)));
  return Math.hypot(x - a.x - t * dx, z - a.z - t * dz);
}

/** 1 on a feature's point or line, falling to 0 at `width` metres away. */
function reach(f: Feature, x: number, z: number): number {
  const p = f.points;
  let d = Math.hypot(x - p[0].x, z - p[0].z);
  for (let i = 1; i < p.length; i++) d = Math.min(d, toSegment(x, z, p[i - 1], p[i]));
  return Math.max(0, 1 - d / f.width);
}

/** Each zone's ground, gentle at its spawn and areas. Built once per manifest so colliders stay put. */
export function groundsOf(m: Manifest): Record<string, Ground> {
  return Object.fromEntries(
    m.zones.map((z) => {
      const areas = m.instances.filter((i) => i.zone_id === z.id && i.type === "area").map((a) => a.position);
      const features = z.features ?? [];
      const g: Ground = { terrain: z.terrain, flats: [z.spawn, ...areas], features, look: lookOf(z), levels: [] };
      // Plateau tops sit on the base hills; lake surfaces at the ground (with every landform) at their centre.
      g.levels = features.map((f) => (f.kind === "plateau" ? hillsAt(g, f.points[0].x, f.points[0].z) + f.height : 0));
      g.levels = features.map((f, i) => (f.kind === "lake" ? landAt(g, f.points[0].x, f.points[0].z) : g.levels[i]));
      return [z.id, g];
    }),
  );
}

/**
 * The base hills at (x, z). Layers of noise make rolling hills; `roughness` adds small bumps and
 * `height_scale` sets the overall relief. Ground near a flat spot is gentler so places stay walkable.
 */
function hillsAt(ground: Ground, x: number, z: number): number {
  const t = ground.terrain;
  let amplitude = 1, frequency = 1 / FEATURE, sum = 0, total = 0;
  for (let i = 0; i < OCTAVES; i++) {
    sum += amplitude * noise(t.seed + i * 1013, x * frequency, z * frequency);
    total += amplitude;
    amplitude *= 0.3 + 0.4 * t.roughness;
    frequency *= 2;
  }
  const nearest = Math.min(...ground.flats.map(([fx, , fz]) => Math.hypot(x - fx, z - fz)));
  const calm = Math.min(1, nearest / FLAT_RADIUS);
  return t.height_scale * (sum / total - 0.5) * (0.1 + 0.9 * calm * calm);
}

/** The hills plus the landforms that raise, lower or flatten them. */
function landAt(ground: Ground, x: number, z: number): number {
  let h = hillsAt(ground, x, z);
  ground.features.forEach((f, i) => {
    const t = reach(f, x, z);
    if (t <= 0) return;
    if (f.kind === "peak" || f.kind === "ridge") h += f.height * smooth(t);
    else if (f.kind === "cliff") h += f.height * smooth(Math.min(1, 3 * t));
    else if (f.kind === "valley") h -= f.height * smooth(t);
    else if (f.kind === "plateau") h += (ground.levels[i] - h) * smooth(Math.min(1, 2.5 * t));
  });
  return h;
}

/** Ground height at (x, z): the land, with lake basins and river channels cut into it. */
export function heightAt(ground: Ground, x: number, z: number): number {
  let h = landAt(ground, x, z);
  ground.features.forEach((f, i) => {
    const t = reach(f, x, z);
    if (t <= 0) return;
    if (f.kind === "lake") h += (ground.levels[i] - f.height - h) * smooth(Math.min(1, 2 * t));
    else if (f.kind === "river") h -= f.height * smooth(Math.min(1, 2 * t));
  });
  return h;
}

/** The ground's colour at (x, z), where it is `h` high: water, road, snow above the snow line, or plain ground. */
export function colourAt(ground: Ground, x: number, z: number, h: number): string {
  const look = ground.look;
  for (const [i, f] of ground.features.entries()) {
    if (f.kind !== "lake" && f.kind !== "river" && f.kind !== "road") continue;
    const t = reach(f, x, z);
    if (f.kind === "lake" ? t > 0 && h < ground.levels[i] : t > 0.5) return f.kind === "road" ? look.road : look.water;
  }
  return look.snow_line != null && h > look.snow_line ? look.snow : look.ground;
}

/** The terrain mesh, centred on the origin, sampled from `heightAt` and coloured by `colourAt`. */
export function terrainGeometry(ground: Ground): THREE.BufferGeometry {
  const size = ground.terrain.size;
  const geometry = new THREE.PlaneGeometry(size, size, SEGMENTS, SEGMENTS);
  geometry.rotateX(-Math.PI / 2);
  const position = geometry.attributes.position;
  const colours = new Float32Array(position.count * 3);
  const colour = new THREE.Color();
  for (let i = 0; i < position.count; i++) {
    const x = position.getX(i), z = position.getZ(i), h = heightAt(ground, x, z);
    position.setY(i, h);
    colour.set(colourAt(ground, x, z, h)).toArray(colours, 3 * i);
  }
  geometry.setAttribute("color", new THREE.BufferAttribute(colours, 3));
  geometry.computeVertexNormals();
  return geometry;
}

const grids = new WeakMap<Ground, Float32Array>();

/** `heightAt` at every corner of the terrain mesh's grid, row by row along z. */
function gridOf(ground: Ground): Float32Array {
  let grid = grids.get(ground);
  if (grid) return grid;
  const size = ground.terrain.size;
  const cell = size / SEGMENTS;
  grid = new Float32Array((SEGMENTS + 1) ** 2);
  for (let iz = 0; iz <= SEGMENTS; iz++)
    for (let ix = 0; ix <= SEGMENTS; ix++) grid[iz * (SEGMENTS + 1) + ix] = heightAt(ground, ix * cell - size / 2, iz * cell - size / 2);
  grids.set(ground, grid);
  return grid;
}

/** Height of the drawn terrain mesh at (x, z): `heightAt` between the grid's corners, along the mesh's own
 * triangles, so whatever stands on it touches the ground that is drawn rather than floating or sinking. */
export function surfaceAt(ground: Ground, x: number, z: number): number {
  const size = ground.terrain.size;
  const cell = size / SEGMENTS;
  const gx = Math.min(Math.max((x + size / 2) / cell, 0), SEGMENTS);
  const gz = Math.min(Math.max((z + size / 2) / cell, 0), SEGMENTS);
  const ix = Math.min(Math.floor(gx), SEGMENTS - 1);
  const iz = Math.min(Math.floor(gz), SEGMENTS - 1);
  const fx = gx - ix;
  const fz = gz - iz;
  const grid = gridOf(ground);
  const at = (dx: number, dz: number) => grid[(iz + dz) * (SEGMENTS + 1) + ix + dx];
  // each cell is two triangles split from (ix, iz + 1) to (ix + 1, iz), as THREE.PlaneGeometry lays them
  return fx + fz <= 1
    ? at(0, 0) + (at(1, 0) - at(0, 0)) * fx + (at(0, 1) - at(0, 0)) * fz
    : at(1, 1) + (at(0, 1) - at(1, 1)) * (1 - fx) + (at(1, 0) - at(1, 1)) * (1 - fz);
}
