import assert from "node:assert/strict";
import { test } from "node:test";
import { clearLine, findPath, floorAt, navGrid, pushOut, sight, type Solid } from "./collision.ts";

const flat = () => 0;
const box = (id: string, x: number, z: number, hx: number, hz: number, height = 4, angle = 0): Solid => ({ id, at: { x, y: 0, z }, hx, hz, angle, height, round: false, moves: false });

test("a body walking into a building is pushed back out to its wall", () => {
  const cabin = box("cabin", 0, 0, 1.5, 1.5);
  const p = { x: 0.2, y: 0, z: 1.6 };
  assert.ok(pushOut(p, 0.35, [cabin]));
  assert.ok(Math.abs(p.z - 1.85) < 1e-6 && p.x === 0.2);
  const clear = { x: 5, y: 0, z: 5 };
  assert.ok(!pushOut(clear, 0.35, [cabin]));
});

test("a turned building blocks along its own sides", () => {
  const wall = box("wall", 0, 0, 3, 0.2, 3, Math.PI / 4);
  const p = { x: 1, y: 0, z: -1.05 }; // on the wall's long side, which runs from (-2.1, 2.1) to (2.1, -2.1)
  assert.ok(pushOut(p, 0.35, [wall]));
  assert.ok(Math.abs(p.x + p.z) / Math.SQRT2 >= 0.2 + 0.35 - 1e-6);
});

test("a body above a crate stands on it, and one below it is blocked by it", () => {
  const crate = box("crate", 0, 0, 0.5, 0.5, 1);
  assert.equal(floorAt(0, 0, 1.2, [crate], flat), 1);
  assert.equal(floorAt(0, 0, 0, [crate], flat), 0);
  const top = { x: 0.1, y: 1, z: 0.1 };
  assert.ok(!pushOut(top, 0.35, [crate]), "standing on it isn't bumping into it");
  const low = { x: 0.1, y: 0.1, z: 0.6 };
  assert.ok(pushOut(low, 0.35, [crate]));
});

test("characters are round, and one who left the world isn't solid", () => {
  let here = true;
  const npc: Solid = { id: "jo", at: { x: 0, y: 0, z: 0 }, hx: 0.35, hz: 0.35, angle: 0, height: 1.8, round: true, moves: true, active: () => here };
  const p = { x: 0.3, y: 0, z: 0 };
  assert.ok(pushOut(p, 0.35, [npc]));
  assert.ok(Math.abs(p.x - 0.7) < 1e-6);
  here = false;
  const q = { x: 0.3, y: 0, z: 0 };
  assert.ok(!pushOut(q, 0.35, [npc]));
  assert.ok(!pushOut({ x: 0.3, y: 0, z: 0 }, 0.35, [{ ...npc, active: undefined }], "jo"), "a body never bumps into itself");
  const you = { x: 4, y: 0, z: 4 };
  assert.ok(!pushOut(you, 0.38, [{ ...npc, id: "player", at: you, active: undefined }]), "a body passed by position never bumps into itself either");
  assert.deepEqual(you, { x: 4, y: 0, z: 4 });
});

test("the camera stops in front of a wall between it and the player", () => {
  const wall = box("wall", 0, 3, 2, 0.2, 4);
  const t = sight({ x: 0, y: 1.8, z: 0 }, { x: 0, y: 2, z: 7 }, [wall], flat);
  assert.ok(t > 0.35 && t < 0.42, String(t));
  assert.equal(sight({ x: 0, y: 1.8, z: 0 }, { x: 0, y: 2, z: -7 }, [wall], flat), 1);
  const hill = (x: number, z: number) => (z > 4 ? 5 : 0);
  assert.ok(sight({ x: 0, y: 1.8, z: 0 }, { x: 0, y: 2, z: 7 }, [], hill) < 0.6, "nor inside a hill");
});

test("paths go around buildings and water, and stop beside a building they lead to", () => {
  const wall = box("wall", 0, 0, 10, 0.5);
  const pond = (x: number, z: number) => Math.hypot(x - 20, z) < 4;
  const g = navGrid(64, [wall], pond);
  const path = findPath(g, { x: 0, z: -6 }, { x: 0, z: 6 });
  assert.ok(path.length >= 2, "it turns at the wall's end");
  let here = { x: 0, z: -6 };
  for (const p of path) {
    assert.ok(clearLine(g, here, p), `blocked between ${JSON.stringify(here)} and ${JSON.stringify(p)}`);
    here = p;
  }
  assert.deepEqual(path.at(-1), { x: 0, z: 6 });
  assert.deepEqual(findPath(g, { x: 0, z: -6 }, { x: 5, z: -6 }), [{ x: 5, z: -6 }], "nothing in the way: straight there");
  const inside = findPath(g, { x: 0, z: -6 }, { x: 0, z: 0 }).at(-1)!;
  assert.ok(Math.abs(inside.z) > 0.5 && Math.abs(inside.z) < 2.5, "next to the wall, not in it");
  assert.ok(findPath(g, { x: 14, z: 0 }, { x: 26, z: 0 }).every((p) => !pond(p.x, p.z)));
});

test("straight stretches of a path keep clear of a crate that only covers the edge of open cells", () => {
  const crate = box("crate", 0.45, 0.45, 0.5, 0.5, 1);
  const g = navGrid(32, [crate]);
  const from = { x: -4, z: 1.2 }, to = { x: 5, z: 1.2 };
  let here = from;
  for (const p of findPath(g, from, to)) {
    for (let k = 0; k <= 50; k++) {
      const q = { x: here.x + ((p.x - here.x) * k) / 50, y: 0, z: here.z + ((p.z - here.z) * k) / 50 };
      assert.ok(!pushOut(q, 0.35, [crate]), `the path runs into the crate at ${q.x.toFixed(2)}, ${q.z.toFixed(2)}`);
    }
    here = p;
  }
});

test("a goal in the same open cell still gets a waypoint when a crate corner is in the way", () => {
  const crate = box("crate", 0.45, 0.45, 0.5, 0.5, 1);
  const g = navGrid(32, [crate]);
  const from = { x: 1.05, z: 1.45 }, to = { x: 1.45, z: 1.05 };
  assert.deepEqual(findPath(g, from, to), [to]);
});
