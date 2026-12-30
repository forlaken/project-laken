/** Deterministic terrain: the same Terrain params always give the same ground. */
import * as THREE from "three";
import type { Terrain } from "./manifest";

const SEGMENTS = 128; // grid cells per side of the terrain mesh
const FEATURE = 48; // metres between the largest hills
const OCTAVES = 5;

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

/**
 * Ground height at (x, z). Layers of noise make rolling hills; `roughness` adds small bumps and
 * `height_scale` sets the overall relief. The centre is flattened so the play area stays walkable.
 */
export function heightAt(t: Terrain, x: number, z: number): number {
  let amplitude = 1, frequency = 1 / FEATURE, sum = 0, total = 0;
  for (let i = 0; i < OCTAVES; i++) {
    sum += amplitude * noise(t.seed + i * 1013, x * frequency, z * frequency);
    total += amplitude;
    amplitude *= 0.3 + 0.4 * t.roughness;
    frequency *= 2;
  }
  const edge = Math.min(1, Math.hypot(x, z) / (t.size / 2));
  return t.height_scale * (sum / total - 0.5) * (0.3 + 0.7 * edge * edge);
}

/** The terrain mesh, centred on the origin, sampled from `heightAt`. */
export function terrainGeometry(t: Terrain): THREE.BufferGeometry {
  const geometry = new THREE.PlaneGeometry(t.size, t.size, SEGMENTS, SEGMENTS);
  geometry.rotateX(-Math.PI / 2);
  const position = geometry.attributes.position;
  for (let i = 0; i < position.count; i++) position.setY(i, heightAt(t, position.getX(i), position.getZ(i)));
  geometry.computeVertexNormals();
  return geometry;
}
