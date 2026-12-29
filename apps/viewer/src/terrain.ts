/** Deterministic terrain: the same Terrain params always give the same ground. */
import * as THREE from "three";
import type { Manifest, Point, Terrain } from "./manifest";

const SEGMENTS = 128; // grid cells per side of the terrain mesh
const FEATURE = 48; // metres between the largest hills
const OCTAVES = 5;
const FLAT_RADIUS = 40; // metres over which ground eases from gentle (at a flat spot) to full relief

/** A zone's terrain plus the spots (spawn, area centres) where the ground is kept gentle and walkable. */
export interface Ground {
  terrain: Terrain;
  flats: Point[];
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

/** Each zone's ground, gentle at its spawn and areas. Built once per manifest so colliders stay put. */
export function groundsOf(m: Manifest): Record<string, Ground> {
  return Object.fromEntries(
    m.zones.map((z) => {
      const areas = m.instances.filter((i) => i.zone_id === z.id && i.type === "area").map((a) => a.position);
      return [z.id, { terrain: z.terrain, flats: [z.spawn, ...areas] }];
    }),
  );
}

/**
 * Ground height at (x, z). Layers of noise make rolling hills; `roughness` adds small bumps and
 * `height_scale` sets the overall relief. Ground near a flat spot is gentler so places stay walkable.
 */
export function heightAt(ground: Ground, x: number, z: number): number {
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

/** The terrain mesh, centred on the origin, sampled from `heightAt`. */
export function terrainGeometry(ground: Ground): THREE.BufferGeometry {
  const size = ground.terrain.size;
  const geometry = new THREE.PlaneGeometry(size, size, SEGMENTS, SEGMENTS);
  geometry.rotateX(-Math.PI / 2);
  const position = geometry.attributes.position;
  for (let i = 0; i < position.count; i++) position.setY(i, heightAt(ground, position.getX(i), position.getZ(i)));
  geometry.computeVertexNormals();
  return geometry;
}
