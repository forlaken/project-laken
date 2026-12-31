import assert from "node:assert/strict";
import { test } from "node:test";
import { Prompts } from "./prompts.ts";

test("a module clearing its prompt every frame doesn't erase another's", () => {
  const p = new Prompts();
  p.set("ski_lift_ride", "E: ride the lift");
  p.set("sledding", null);
  assert.equal(p.shown("core"), "E: ride the lift");
});

test("the module in control wins, else the newest change", () => {
  const p = new Prompts();
  p.set("dialogue", "E: talk to Jo");
  p.set("sledding", "G: grab the sled");
  p.set("dialogue", "E: talk to Jo"); // unchanged text keeps its age
  assert.equal(p.shown("core"), "G: grab the sled");
  assert.equal(p.shown("dialogue"), "E: talk to Jo");
  p.set("sledding", null);
  assert.equal(p.shown("core"), "E: talk to Jo");
});
