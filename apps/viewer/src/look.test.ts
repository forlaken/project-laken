// Run with `npm run test` (Node 22.6+).
import assert from "node:assert/strict";
import { test } from "node:test";
import { shapeFor } from "./look.ts";
import type { Instance } from "./manifest.ts";

const landmark = (name: string, asset_query = ""): Instance => ({
  id: "x", zone_id: "z", type: "landmark", name, position: [0, 0, 0], rotation_y: 0, asset: null, placeholder: "box", asset_query, dialogue_graph_id: null,
});

test("a place people go into reads as a building, in the same box as any landmark", () => {
  for (const name of ["Harbour Inn", "Town 1 General Shop", "Old mill"]) assert.equal(shapeFor(landmark(name)).building, true, name);
  assert.equal(shapeFor(landmark("Landmark", "a small bakery")).building, true, "its asset query counts too");
  for (const name of ["Village well", "Statue of the founder", "Barrel"]) assert.notEqual(shapeFor(landmark(name)).building, true, name);
  const { width, height } = shapeFor(landmark("Harbour Inn"));
  assert.deepEqual({ width, height }, { width: 3, height: 4 }, "collision and models keep the placeholder's size");
});
