/**
 * The fixed inventory and shop rules: money, goods, buying and selling, as changes to the saved Progress. Owning a
 * good sets the flag owns_<id>, so quests, dialogue and NPC reactions can depend on it. story.ts draws the panels.
 */
import type { Good, Manifest, Shop } from "./manifest";
import { money, type Progress } from "./quests.ts";

export interface Trade {
  progress: Progress;
  note: string;
}

export const goodOf = (m: Manifest, id: string): Good | undefined => (m.goods ?? []).find((g) => g.id === id);
export const nameOfGood = (m: Manifest, id: string) => goodOf(m, id)?.name ?? id;
export const shopOf = (m: Manifest, keeper: string): Shop | undefined => (m.shops ?? []).find((s) => s.keeper === keeper);
export const priceIn = (m: Manifest, s: Shop, good: string) => s.stock.find((i) => i.good === good)?.price ?? goodOf(m, good)?.price ?? 0;
export const sellPrice = (m: Manifest, good: string) => Math.floor((goodOf(m, good)?.price ?? 0) / 2);
export const count = (p: Progress, good: string) => p.bag?.[good] ?? 0;
export const currency = (m: Manifest) => m.economy?.currency ?? "coins";

/** `n` more of a good (fewer when negative, never below none); owns_<good> holds while any are left. */
export function give(p: Progress, good: string, n = 1): Progress {
  const left = Math.max(0, count(p, good) + n);
  const bag = { ...p.bag };
  if (left > 0) bag[good] = left;
  else delete bag[good];
  const owns = `owns_${good}`;
  const flags = left > 0 ? (p.flags.includes(owns) ? p.flags : [...p.flags, owns]) : p.flags.filter((f) => f !== owns);
  return { ...p, bag, flags };
}

export const earn = (m: Manifest, p: Progress, amount: number): Progress => ({ ...p, money: money(m, p) + Math.max(0, amount) });

/** Progress after paying, or null when the player can't afford it. */
export function pay(m: Manifest, p: Progress, amount: number): Progress | null {
  const have = money(m, p);
  return amount > have ? null : { ...p, money: have - Math.max(0, amount) };
}

export function buy(m: Manifest, p: Progress, s: Shop, good: string): Trade {
  const price = priceIn(m, s, good);
  const paid = pay(m, p, price);
  if (!paid) return { progress: p, note: `You can't afford ${nameOfGood(m, good)} (${price} ${currency(m)})` };
  return { progress: give(paid, good), note: `Bought ${nameOfGood(m, good)} for ${price} ${currency(m)}` };
}

/** A good the story asks the player to own that no shop sells: selling it could lock a quest for good. */
const storyNeeds = (m: Manifest, good: string) => {
  if ((m.shops ?? []).some((s) => s.stock.some((i) => i.good === good))) return false;
  const required = new Set<string>(); // every flag a quest, dialogue choice or NPC reaction requires
  JSON.stringify([m.quests ?? [], m.dialogues ?? [], m.instances], (key, v) => {
    if (key === "requires" && Array.isArray(v)) v.forEach((f) => required.add(f));
    return v;
  });
  return required.has(`owns_${good}`);
};

/** Goods in the bag this shop would buy; key items and goods the story still needs are never sold. */
export const sellable = (m: Manifest, p: Progress, s: Shop) =>
  s.buys === false
    ? []
    : Object.keys(p.bag ?? {}).filter((g) => count(p, g) > 0 && goodOf(m, g) && goodOf(m, g)!.kind !== "key" && !storyNeeds(m, g));

export function sell(m: Manifest, p: Progress, s: Shop, good: string): Trade {
  if (!sellable(m, p, s).includes(good)) return { progress: p, note: `${s.name} won't buy that` };
  const price = sellPrice(m, good);
  return { progress: earn(m, give(p, good, -1), price), note: `Sold ${nameOfGood(m, good)} for ${price} ${currency(m)}` };
}
