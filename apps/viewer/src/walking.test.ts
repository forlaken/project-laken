import assert from "node:assert/strict";
import { test } from "node:test";
import { CORE_DEFAULTS, cameraOffset } from "./walking.ts";

test("each camera mode places the camera where it should", () => {
  const behind = cameraOffset(CORE_DEFAULTS, 0, 0);
  assert.deepEqual(behind.eye.map((n) => +n.toFixed(2)), [0, 1.9, 7]); // facing -z, so behind is +z
  const shoulder = cameraOffset({ ...CORE_DEFAULTS, camera_mode: 1 }, 0, 0);
  assert.ok(shoulder.eye[0] > 0 && shoulder.eye[2] < 7);
  const top = cameraOffset({ ...CORE_DEFAULTS, camera_mode: 2 }, 0, 0);
  assert.ok(top.eye[1] > 10 && top.look[1] === 0);
  const first = cameraOffset({ ...CORE_DEFAULTS, camera_mode: 3 }, 0, 0.35);
  assert.deepEqual(first.eye, [0, 1.9, 0]);
  assert.ok(first.look[2] < 0);
});
