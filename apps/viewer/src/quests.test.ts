// Run with `npm run test` (Node 22.6+).
import assert from "node:assert/strict";
import { test } from "node:test";
import type { Instance, Manifest, Quest } from "./manifest.ts";
import { advance, checkQuests, collected, fresh, goals, objective, offers, startNode } from "./quests.ts";

const npc = (id: string, type: Instance["type"] = "npc") => ({ id, type, name: id.toUpperCase() }) as Instance;
const quest = (id: string, giver: string, extra: Partial<Quest> = {}): Quest =>
  ({ id, title: id, description: "", giver, prerequisites: [], ...extra });
const world = (...quests: Quest[]) =>
  ({
    instances: [npc("hero", "hero"), npc("mira"), npc("jax"), npc("elk", "creature"), npc("ski_a", "item"), npc("ski_b", "item")],
    mechanics: [{ id: "lift", name: "riding the lift", description: "" }],
    quests,
    dialogues: [],
  }) as unknown as Manifest;

test("a quest saved before steps: talk to the giver, reach the target, return", () => {
  const m = world(quest("hunt", "mira", { target_entity: "elk" }));
  let p = advance(m, fresh(), { near: "elk" }).progress;
  assert.deepEqual(p.quests, {}, "reaching the target before the quest starts does nothing");
  p = advance(m, p, { talk: "mira" }).progress;
  assert.equal(p.quests.hunt.state, "active");
  assert.deepEqual(goals(m, p), new Set(["elk"]));
  p = advance(m, p, { near: "elk" }).progress;
  assert.equal(p.quests.hunt.state, "returning");
  assert.equal(objective(m, m.quests![0], p), "Return to MIRA");
  const done = advance(m, p, { talk: "mira" });
  assert.equal(done.progress.quests.hunt.state, "done");
  assert.deepEqual(done.notes, ["Quest complete: hunt"]);
});

test("steps in order: collect items, use a mechanic, an event; then flags and the reward", () => {
  const steps = [
    { kind: "collect" as const, items: ["ski_a", "ski_b"], text: "Find the lost skis" },
    { kind: "use" as const, target: "lift" },
    { kind: "event" as const, target: "finished_run" },
  ];
  const m = world(quest("skis", "jax", { steps, sets: ["jo_trusts_you"], reward: "a faster board" }), quest("next", "mira", { requires: ["jo_trusts_you"], target_entity: "elk" }));
  let p = advance(m, fresh(), { talk: "jax" }).progress;
  assert.deepEqual(offers(m, p), new Set(), "mira's quest needs the flag");
  p = advance(m, p, { use: "lift" }).progress;
  assert.equal(p.quests.skis.step, 0, "steps happen in order");
  p = advance(m, p, { near: "ski_a" }).progress;
  assert.equal(objective(m, m.quests![0], p), "Find the lost skis (1/2)");
  assert.deepEqual(collected(m, p), new Set(["ski_a"]));
  p = advance(m, p, { near: "ski_b" }).progress;
  p = advance(m, p, { use: "lift" }).progress;
  p = advance(m, p, { event: "finished_run" }).progress;
  const done = advance(m, p, { talk: "jax" });
  assert.deepEqual(done.notes, ["Quest complete: skis (a faster board)"]);
  assert.deepEqual(done.progress.flags, ["jo_trusts_you"]);
  assert.deepEqual(offers(m, done.progress), new Set(["mira"]));
});

test("dialogue choices set flags, and flags pick where a conversation starts", () => {
  const m = world(quest("help", "mira", { requires: ["agreed"], target_entity: "elk" }));
  const d = { id: "dd", entity_id: "mira", start_node: "aa", nodes: [{ id: "aa", speaker: "M", text: "Hi", choices: [] }, { id: "bb", speaker: "M", text: "Thanks", choices: [] }], start_when: [{ requires: ["agreed"], node: "bb" }] };
  let p = advance(m, fresh(), { talk: "mira" }).progress;
  assert.deepEqual(p.quests, {});
  assert.equal(startNode(d, p)?.id, "aa");
  p = advance(m, p, { flags: ["agreed"], talk: "mira" }).progress;
  assert.equal(p.quests.help.state, "active");
  assert.equal(startNode(d, p)?.id, "bb");
});

test("the quest check reports quests that can't be finished and why", () => {
  const m = world(
    quest("first", "jax", { target_entity: "elk" }),
    quest("second", "mira", { steps: [{ kind: "use", target: "gondola" }] }),
    quest("third", "mira", { target_entity: "jax", prerequisites: ["second"] }),
    quest("fourth", "jax", { requires: ["never"], target_entity: "elk" }),
  );
  m.dialogues = [{ id: "dd", entity_id: "jax", start_node: "aa", nodes: [{ id: "aa", speaker: "J", text: "Hi", choices: [] }] }];
  assert.deepEqual(checkQuests(m), [
    "second can't be finished: step 1 (use gondola) can't be done",
    "third can't be finished: a quest it needs first can't be finished",
    "fourth can't be finished: a flag it requires is never set",
    "MIRA gives a quest but has no dialogue",
  ]);
});

test("the quest check can't hand a quest in to a character a reaction hid, but skips optional replies", () => {
  const mira = { id: "mira", name: "Mira", type: "npc", behavior: { reactions: [{ requires: ["left"], hidden: true }] } };
  const reach = (target: string) => [{ kind: "reach", target }];
  const go = { id: "go", title: "Go", giver: "mira", prerequisites: [], steps: reach("hut2"), sets: [] };
  const m = {
    instances: [{ id: "me", name: "Me", type: "hero" }, mira, { id: "hut", name: "Hut", type: "landmark" }, { id: "hut2", name: "Hut 2", type: "landmark" }],
    quests: [go],
    dialogues: [{ id: "d", entity_id: "mira", start: "a", nodes: [{ id: "a", text: "Hi", choices: [{ text: "Bye", sets: ["left"] }] }] }],
  } as unknown as Manifest;
  assert.deepEqual(checkQuests(m), []); // the player can leave without saying bye
  const away = { id: "away", title: "Away", giver: "me", prerequisites: [], steps: reach("hut"), sets: ["left"], return_to_giver: false };
  assert.deepEqual(checkQuests({ ...m, quests: [away, go] } as unknown as Manifest), []); // hand Go in before going to the hut
  const late = { ...go, requires: ["left"] }; // only offered once Mira has left
  assert.match(checkQuests({ ...m, quests: [away, late] } as unknown as Manifest).join(), /Go can't be finished/);
});

test("the quest check takes a reply that unlocks a quest before another quest sends its giver away", () => {
  const mira = { id: "mira", name: "Mira", type: "npc", behavior: { reactions: [{ requires: ["left"], hidden: true }] } };
  const m = {
    instances: [{ id: "me", name: "Me", type: "hero" }, mira, { id: "hut", name: "Hut", type: "landmark" }, { id: "well", name: "Well", type: "landmark" }],
    quests: [
      { id: "away", title: "Away", giver: "me", prerequisites: [], steps: [{ kind: "reach", target: "hut" }], sets: ["left"], return_to_giver: false },
      { id: "help", title: "Help", giver: "mira", prerequisites: [], requires: ["asked"], steps: [{ kind: "reach", target: "well" }], sets: [] },
    ],
    dialogues: [{ id: "d", entity_id: "mira", start_node: "a", nodes: [{ id: "a", text: "Hi", choices: [{ text: "Can I help?", sets: ["asked"] }] }] }],
  } as unknown as Manifest;
  assert.deepEqual(checkQuests(m), []);
});

test("an item a later quest needs comes back after an earlier quest collected it", () => {
  const step = { kind: "collect" as const, items: ["ski"] };
  const m = {
    instances: [{ id: "mira", name: "Mira", type: "npc" }, { id: "ski", name: "Ski", type: "item" }],
    quests: [
      { id: "one", title: "One", giver: "mira", prerequisites: [], steps: [step], return_to_giver: false },
      { id: "two", title: "Two", giver: "mira", prerequisites: ["one"], steps: [step], return_to_giver: false },
    ],
  } as unknown as Manifest;
  let p = advance(m, fresh(), { talk: "mira" }).progress;
  p = advance(m, p, { near: "ski" }).progress;
  assert.equal(p.quests.one.state, "done");
  assert.ok(!collected(m, p).has("ski"));
  p = advance(m, p, { talk: "mira" }).progress;
  p = advance(m, p, { near: "ski" }).progress;
  assert.equal(p.quests.two.state, "done");
  assert.ok(collected(m, p).has("ski"));
});
