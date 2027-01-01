import assert from "node:assert/strict";
import { test } from "node:test";
import * as THREE from "three";
import { fitScale, gait } from "./art.ts";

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
