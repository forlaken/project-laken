// Run with `npm run test` (Node 22.6+).
import assert from "node:assert/strict";
import { test } from "node:test";
import * as THREE from "three";
import type { Behavior } from "./manifest.ts";
import { doing, hourAt, walk } from "./npcs.ts";

const jo: Behavior = {
  activity: "idle",
  schedule: [
    { from_hour: 8, activity: "patrol", route: ["lift", "lodge"] },
    { from_hour: 18, activity: "idle", at: "lodge" },
  ],
  reactions: [{ requires: ["storm"], activity: "idle", at: "lodge", line: "Lift's closed!" }],
};

test("the schedule entry that started last applies, wrapping past midnight", () => {
  assert.equal(doing(jo, 9, []).activity, "patrol");
  assert.equal(doing(jo, 20, []).at, "lodge");
  assert.equal(doing(jo, 3, []).at, "lodge", "before 8 it's still yesterday evening's entry");
  assert.equal(doing({ activity: "wander" }, 12, []).activity, "wander");
});

test("a reaction overrides the schedule once its flags are set", () => {
  assert.equal(doing(jo, 9, ["storm"]).line, "Lift's closed!");
});

test("the clock starts at 9 and a day lasts dayMinutes", () => {
  assert.equal(hourAt(0, 10), 9);
  assert.equal(hourAt(300, 10), 21);
  assert.equal(hourAt(600, 10), 9);
});

test("walking moves toward the goal without overshooting", () => {
  const at = new THREE.Vector3(0, 0, 0);
  assert.equal(walk(at, new THREE.Vector3(3, 0, 4), 1), false);
  assert.deepEqual([at.x, at.z], [0.6, 0.8]);
  assert.equal(walk(at, new THREE.Vector3(3, 0, 4), 10), true);
});
