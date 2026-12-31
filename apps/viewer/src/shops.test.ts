// Run with `npm run test` (Node 22.6+).
import assert from "node:assert/strict";
import { test } from "node:test";
import type { Instance, Manifest } from "./manifest.ts";
import { advance, checkQuests, fresh, money } from "./quests.ts";
import { buy, count, give, pay, sell, sellable } from "./shops.ts";

const npc = (id: string, type: Instance["type"] = "npc") => ({ id, type, name: id }) as Instance;
const shop = { id: "tackle", name: "Tackle shop", keeper: "merchant", stock: [{ good: "rod" }, { good: "bait", price: 1 }] };
const m = {
  instances: [npc("hero", "hero"), npc("merchant"), npc("tobias")],
  goods: [
    { id: "rod", name: "Oak rod", price: 12 },
    { id: "bait", name: "Bait", price: 2 },
    { id: "letter", name: "Sealed letter", price: 0, kind: "key" },
  ],
  shops: [shop],
  economy: { currency: "shillings", start_money: 15 },
  quests: [],
  dialogues: [],
} as unknown as Manifest;

test("buying pays the shop's price, fills the bag and sets owns_<good>", () => {
  let t = buy(m, fresh(), shop, "rod");
  assert.equal(t.note, "Bought Oak rod for 12 shillings");
  assert.equal(money(m, t.progress), 3);
  assert.equal(count(t.progress, "rod"), 1);
  assert.ok(t.progress.flags.includes("owns_rod"));
  t = buy(m, t.progress, shop, "rod");
  assert.match(t.note, /can't afford/);
  assert.equal(count(t.progress, "rod"), 1);
  t = buy(m, t.progress, shop, "bait");
  assert.equal(money(m, t.progress), 2, "the stock's own price wins over the good's");
});

test("selling gives half the base price; key items and shops that don't buy refuse", () => {
  let p = give(give(fresh(), "rod"), "letter");
  assert.deepEqual(sellable(m, p, shop), ["rod"]);
  p = sell(m, p, shop, "rod").progress;
  assert.equal(money(m, p), 21);
  assert.equal(count(p, "rod"), 0);
  assert.ok(!p.flags.includes("owns_rod"), "selling the last one ends owning it");
  assert.ok(give(give(give(p, "rod"), "rod"), "rod", -1).flags.includes("owns_rod"));
  assert.deepEqual(sellable(m, give(p, "rod"), { ...shop, buys: false }), []);
  assert.equal(pay(m, p, 22), null);
  assert.equal(money(m, pay(m, p, 21)!), 0);
});

test("a quest pays money and goods, and one that needs a bought good can be finished", () => {
  const quests = [
    { id: "regatta", title: "Regatta", description: "", giver: "tobias", prerequisites: [], steps: [{ kind: "talk", target: "tobias" }], return_to_giver: false, reward_money: 10, reward_goods: ["bait"] },
    { id: "big_catch", title: "Big catch", description: "", giver: "merchant", prerequisites: [], requires: ["owns_rod"], steps: [{ kind: "talk", target: "merchant" }], return_to_giver: false },
  ];
  const w = { ...m, quests } as unknown as Manifest;
  const p = advance(w, fresh(), { talk: "tobias" }).progress;
  assert.equal(p.quests.regatta.state, "done");
  assert.equal(money(w, p), 25);
  assert.equal(count(p, "bait"), 1);
  const unfinished = (x: Manifest) => checkQuests(x).filter((s) => s.includes("can't be finished"));
  assert.deepEqual(unfinished(w), []);
  assert.deepEqual(unfinished({ ...w, shops: [] } as Manifest), ["Big catch can't be finished: a flag it requires is never set"]);
});

test("a reward a later quest needs and no shop sells can't be sold", () => {
  const medal = { id: "medal", name: "Regatta medal", price: 10 };
  const later = { id: "club", title: "Rowing club", giver: "tobias", requires: ["owns_medal"], steps: [{ kind: "talk", target: "tobias" }] };
  const world = { ...m, goods: [...m.goods!, medal], quests: [later] } as unknown as Manifest;
  const p = give(give(fresh(), "medal"), "bait");
  assert.deepEqual(sellable(world, p, shop), ["bait"]);
  assert.deepEqual(sellable(world, give(p, "rod"), shop), ["bait", "rod"], "a good a shop sells can be bought back");
  const awarded = { ...world, quests: [{ ...later, requires: [], sets: ["owns_medal"] }] } as unknown as Manifest;
  assert.deepEqual(sellable(awarded, p, shop), ["medal", "bait"], "setting the flag isn't needing it");
});
