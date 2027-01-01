import assert from "node:assert/strict";
import { test } from "node:test";
import type { Feature, Manifest } from "./manifest.ts";
import * as THREE from "three";
import { colourAt, groundsOf, heightAt, surfaceAt, terrainGeometry } from "./terrain.ts";

const world = (features: Feature[]): Manifest =>
  ({
    zones: [{ id: "vale", name: "Vale", biome: "meadow", description: "", sky_preset: "day", spawn: [0, 0, 0], terrain: { seed: 1, size: 400, height_scale: 10, roughness: 0.5 }, features }],
    instances: [],
  }) as unknown as Manifest;
const feature = (kind: Feature["kind"], x: number, height: number): Feature => ({ kind, points: [{ x, z: 0 }], width: 40, height, owner: null });

test("landforms raise and lower the hills only within their reach", () => {
  const plain = groundsOf(world([])).vale;
  const shaped = groundsOf(world([feature("peak", 100, 50), feature("valley", -100, 20)])).vale;
  assert.ok(Math.abs(heightAt(shaped, 100, 0) - heightAt(plain, 100, 0) - 50) < 1e-9);
  assert.ok(Math.abs(heightAt(plain, -100, 0) - heightAt(shaped, -100, 0) - 20) < 1e-9);
  assert.equal(heightAt(shaped, 0, 150), heightAt(plain, 0, 150));
});

test("a lake is a basin under a water surface, coloured as water", () => {
  const g = groundsOf(world([feature("lake", 100, 6)])).vale;
  const h = heightAt(g, 100, 0);
  assert.ok(Math.abs(g.levels[0] - h - 6) < 1e-9);
  assert.equal(colourAt(g, 100, 0, h), g.look.water);
  assert.equal(colourAt(g, 0, 150, heightAt(g, 0, 150)), g.look.ground);
});

test("things stand on the drawn ground, not between its corners", () => {
  const g = groundsOf(world([feature("peak", 60, 50), feature("lake", -80, 6), feature("river", 0, 4)])).vale;
  const mesh = new THREE.Mesh(terrainGeometry(g), new THREE.MeshBasicMaterial());
  const ray = new THREE.Raycaster();
  let apart = 0;
  for (let i = 0; i < 300; i++) {
    const x = ((i * 37.3) % 380) - 190;
    const z = ((i * 91.7) % 380) - 190;
    ray.set(new THREE.Vector3(x, 1000, z), new THREE.Vector3(0, -1, 0));
    const drawn = ray.intersectObject(mesh)[0].point.y;
    assert.ok(Math.abs(surfaceAt(g, x, z) - drawn) < 1e-3, `at ${x}, ${z}: ${surfaceAt(g, x, z)} vs ${drawn}`);
    apart = Math.max(apart, Math.abs(heightAt(g, x, z) - drawn));
  }
  assert.ok(apart > 0.05); // the exact height alone floats or sinks
});
