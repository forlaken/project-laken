import assert from "node:assert/strict";
import { test } from "node:test";
import * as THREE from "three";
import { fitScale, gait, variation } from "./art.ts";

test("characters play idle standing, walk, then run, falling back to what the model has", () => {
  const all = () => true;
  assert.equal(gait(0, all), "idle");
  assert.equal(gait(1.5, all), "walk");
  assert.equal(gait(6, all), "run");
  const walkOnly = (n: string) => n === "walk";
  assert.equal(gait(6, walkOnly), "walk");
  assert.equal(gait(0, walkOnly), null);
});

test("models fit their placeholder: characters by height, objects inside height and width", () => {
  assert.equal(fitScale(new THREE.Vector3(1, 2, 1), 1.8, 0.7, true), 0.9);
  assert.equal(fitScale(new THREE.Vector3(8, 2, 4), 4, 3, false), 3 / 8);
});

test("objects sharing a model get their own tint and a height within 6%, the first one unchanged", () => {
  assert.deepEqual(variation(0), { tint: new THREE.Color(1, 1, 1), height: 1 });
  const seen = [1, 2, 3, 4, 5].map((n) => variation(n));
  assert.ok(seen.every((v) => v.height >= 0.94 && v.height <= 1.06 && v.height !== 1));
  assert.equal(new Set(seen.map((v) => v.tint.getHexString())).size, 5);
});
