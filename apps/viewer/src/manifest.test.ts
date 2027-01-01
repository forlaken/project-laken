import assert from "node:assert/strict";
import { test } from "node:test";
import { arrival, type Manifest, mapOf } from "./manifest.ts";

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

test("a save's map and spot win over the hero's, but not over a map asked for", () => {
  const saved = { map: "cave", at: [7, 0, 8] as [number, number, number] };
  assert.deepEqual(mapOf(world, null, saved), { zone: world.zones[1], start: [7, 0, 8] });
  assert.deepEqual(mapOf(world, "town", saved), { zone: world.zones[0], start: [3, 0, 4] });
});

test("travelling arrives by the way back, else where the map starts", () => {
  const back = { id: "back", zone_id: "cave", type: "landmark", position: [20, 0, 0], leads_to: "town" };
  const doors = { ...world, instances: [...world.instances, back] } as unknown as Manifest;
  assert.deepEqual(arrival(doors, "cave", "town"), [16, 0, 0]);
  assert.deepEqual(arrival(doors, "town", "cave"), [3, 0, 4]);
});
