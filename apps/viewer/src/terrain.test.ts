import assert from "node:assert/strict";
import { test } from "node:test";
import type { Feature, Manifest } from "./manifest.ts";
import { colourAt, groundsOf, heightAt } from "./terrain.ts";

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
