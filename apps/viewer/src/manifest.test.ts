import assert from "node:assert/strict";
import { test } from "node:test";
import { type Manifest, mapOf } from "./manifest.ts";

const zone = (id: string, spawn: [number, number, number]) => ({ id, name: id, spawn }) as unknown as Manifest["zones"][number];
const world = {
  zones: [zone("town", [0, 0, 0]), zone("cave", [5, 0, 5])],
  instances: [{ id: "wren", zone_id: "town", type: "hero", position: [3, 0, 4] }],
} as unknown as Manifest;

test("the viewer plays the hero's map, starting at the hero", () => {
  assert.deepEqual(mapOf(world), { zone: world.zones[0], start: [3, 0, 4] });
});

test("another map starts at its spawn, and an unknown map falls back to the hero's", () => {
  assert.deepEqual(mapOf(world, "cave"), { zone: world.zones[1], start: [5, 0, 5] });
  assert.equal(mapOf(world, "gone").zone.id, "town");
});

test("a world without a hero plays its first map", () => {
  const none = { ...world, instances: [] } as Manifest;
  assert.deepEqual(mapOf(none), { zone: world.zones[0], start: [0, 0, 0] });
});
