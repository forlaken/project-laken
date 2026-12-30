// Run with `npm run test` (Node 22.6+).
import assert from "node:assert/strict";
import { test } from "node:test";
import type { Instance, Manifest, Quest } from "./manifest.ts";
import { checkQuests, goals, meet, offers } from "./quests.ts";

const npc = (id: string, type: Instance["type"] = "npc") => ({ id, type, name: id.toUpperCase() }) as Instance;
const quest = (id: string, giver: string, target_entity: string, prerequisites: string[] = []): Quest =>
  ({ id, title: id, description: "", giver, target_entity, prerequisites });
const world = (...quests: Quest[]) =>
  ({ instances: [npc("hero", "hero"), npc("mira"), npc("jax"), npc("elk", "creature")], quests }) as unknown as Manifest;

test("talk to the giver, reach the target, then return to the giver", () => {
  const m = world(quest("hunt", "mira", "elk"));
  let p = meet(m, {}, "elk", false).progress;
  assert.deepEqual(p, {}, "reaching the target before the quest starts does nothing");
  p = meet(m, p, "mira", true).progress;
  assert.equal(p.hunt, "active");
  assert.deepEqual(goals(m, p), new Set(["elk"]));
  p = meet(m, p, "mira", false).progress;
  assert.equal(p.hunt, "active", "walking past the giver doesn't finish it");
  p = meet(m, p, "elk", false).progress;
  assert.equal(p.hunt, "reached");
  assert.deepEqual(goals(m, p), new Set(["mira"]));
  const done = meet(m, p, "mira", true);
  assert.equal(done.progress.hunt, "done");
  assert.deepEqual(done.notes, ["Quest complete: hunt"]);
});

test("a quest whose giver is its target finishes in one conversation", () => {
  const m = world(quest("showdown", "jax", "jax"));
  const { progress, notes } = meet(m, {}, "jax", true);
  assert.equal(progress.showdown, "done");
  assert.deepEqual(notes, ["Quest started: showdown", "Objective done: showdown", "Quest complete: showdown"]);
});

test("prerequisites hold a quest back, and the hero's quests start by themselves", () => {
  const m = world(quest("first", "hero", "jax"), quest("second", "jax", "elk", ["first"]));
  let p = meet(m, {}, "", false).progress;
  assert.deepEqual(p, { first: "active" });
  assert.deepEqual(offers(m, p), new Set());
  p = meet(m, p, "jax", false).progress;
  assert.equal(p.first, "done");
  assert.deepEqual(offers(m, p), new Set(["jax"]));
  assert.equal(meet(m, p, "jax", true).progress.second, "active");
});

test("the quest check plays every quest and reports the ones that can't finish", () => {
  const m = world(quest("first", "jax", "elk"), quest("second", "mira", "ghost", ["first"]), quest("third", "mira", "jax", ["second"]), quest("fourth", "jax", "jax"));
  m.dialogues = [{ id: "d", entity_id: "jax", start_node: "a", nodes: [{ id: "a", speaker: "Jax", text: "Hi", choices: [] }] }];
  assert.deepEqual(checkQuests(m), [
    "second can't be finished: its target ghost isn't in the world",
    "third can't be finished: a quest it needs first can't be finished",
    "fourth ends as soon as it starts: its giver is also its target",
    "MIRA gives a quest but has no dialogue",
  ]);
});
