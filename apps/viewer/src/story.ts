/**
 * The fixed story system: talking, dialogue choices, the quest log, objective markers and collected items, run
 * from the world data by the rules in quests.ts. Every game gets it; generated modules only report events
 * with `game.story.emit(name)` and can read `game.story.flags`. While a conversation is open, game.mode is
 * "dialogue", so the player's controls stay still. Money, goods and shops (shops.ts) are part of it too: talking
 * to a shop's keeper offers its wares, I shows the bag, and modules use owns/count/give/take/earn/pay.
 */
import * as THREE from "three";
import { arrival, type DialogueNode, type Instance } from "./manifest";
import { buy, count, currency, earn, give, nameOfGood, pay, priceIn, sell, sellable, sellPrice, shopOf } from "./shops";
import type { Shop } from "./manifest";
import { money } from "./quests";
import { advance, choicesOf, collected, dialogueOf, fresh, goals, type Happening, objective, offers, type Progress, startNode } from "./quests";
import type { Shared, Ui } from "./runtime";

const TALK = 3; // metres
const NEAR = 2.5;
const AREA = 12; // reaching a named area counts within this
const KEEP_MS = 5000; // how often the player's spot is saved while walking
const esc = (s: string) => s.replace(/[&<>"]/g, (c) => `&#${c.charCodeAt(0)};`);

export interface Story {
  readonly flags: string[];
  readonly talking: string | null; // who the player is talking to
  emit(event: string): void;
  update(): void;
  state(): unknown;
  readonly money: number;
  owns(good: string): boolean;
  count(good: string): number;
  give(good: string, n?: number): void;
  take(good: string, n?: number): void;
  earn(amount: number): void;
  pay(amount: number): boolean; // false when the player can't afford it
}

/** `travel` loads another map once the save says the player is there (GameFrame restarts the game on it). */
export function startStory(
  game: Shared,
  ui: Ui,
  saved: Progress | null,
  save: (p: Progress, spot?: boolean) => void, // spot: only where the player is changed
  travel: (map: string) => void = () => {},
): Story {
  const m = game.manifest;
  // settled against this build: a quest shortened since the save finishes instead of pointing past its steps
  const settled = saved?.quests && saved.flags ? advance(m, saved, {}) : { progress: fresh(), notes: [] };
  let p: Progress = settled.progress;
  if (saved && JSON.stringify(p) !== JSON.stringify(saved)) save(p); // quests this build settles on load
  settled.notes.forEach((n) => ui.toast(n));
  let talking: { who: Instance; node: DialogueNode; before: string } | null = null;
  let lastMode = game.mode;
  const inside = new Set<string>();
  let shopping: { shop: Shop; selling: boolean; page: number } | null = null;
  const PAGE = 9;
  let bagOpen = false;
  let leaving = false;
  let kept = performance.now();
  const markers = new Map<string, THREE.Mesh>();
  const marker = (color: string) => new THREE.Mesh(new THREE.ConeGeometry(0.35, 0.7, 4).rotateX(Math.PI), new THREE.MeshBasicMaterial({ color }));

  const redraw = () => {
    const hidden = collected(m, p);
    for (const [id, e] of Object.entries(game.entities)) if (e.instance.type === "item") e.object.visible = !hidden.has(id);
    const want = new Map<string, string>();
    offers(m, p).forEach((id) => want.set(id, "#fde047"));
    goals(m, p).forEach((id) => want.set(id, "#38bdf8"));
    for (const [id, mesh] of markers) if (!want.has(id)) (mesh.removeFromParent(), markers.delete(id));
    for (const [id, color] of want) {
      const e = game.entities[id];
      if (!e || markers.has(id)) continue;
      const mesh = marker(color);
      mesh.position.y = e.height + 1.2;
      e.object.add(mesh);
      markers.set(id, mesh);
    }
    const active = (m.quests ?? []).filter((q) => p.quests[q.id] && p.quests[q.id].state !== "done");
    if (m.economy) ui.panel("purse", `${money(m, p)} ${esc(currency(m))}`);
    if (bagOpen) {
      const goods = Object.entries(p.bag ?? {}).map(([g, n]) => `<div>${esc(nameOfGood(m, g))}${n > 1 ? ` ×${n}` : ""}</div>`);
      ui.panel("bag", `<b>Bag</b>${goods.join("") || "<div>Empty</div>"}`);
    } else ui.panel("bag", null);
    ui.panel("quests", active.length ? "<b>Quests</b>" + active.map((q) => `<div>${esc(q.title)}: ${esc(objective(m, q, p))}</div>`).join("") : null);
  };
  /** A purchase or a module's change: settle quests that wait on owning something, then save. */
  const commit = (next: Progress, note?: string) => {
    const r = advance(m, next, {});
    p = r.progress;
    if (note) ui.toast(note);
    r.notes.forEach((n) => ui.toast(n));
    save(p);
    redraw();
  };
  const tradeList = () => (!shopping ? [] : shopping.selling ? sellable(m, p, shopping.shop) : shopping.shop.stock.map((s) => s.good));
  const onPage = (list: string[]) => {
    if (!shopping) return [];
    shopping.page = Math.min(shopping.page, Math.max(0, Math.ceil(list.length / PAGE) - 1)); // selling can empty a page
    return list.slice(shopping.page * PAGE, (shopping.page + 1) * PAGE);
  };
  const wares = () => {
    if (!shopping) return;
    const { shop, selling } = shopping;
    const rows = onPage(tradeList()).map((g, i) =>
      selling
        ? `<div>${i + 1}. ${esc(nameOfGood(m, g))} ×${count(p, g)}: ${sellPrice(m, g)}</div>`
        : `<div>${i + 1}. ${esc(nameOfGood(m, g))}: ${priceIn(m, shop, g)}${count(p, g) ? ` (have ${count(p, g)})` : ""}</div>`,
    );
    const more = tradeList().length > PAGE ? ` · N: more (page ${shopping.page + 1}/${Math.ceil(tradeList().length / PAGE)})` : "";
    const head = `<b>${esc(shop.name)}</b><div>${selling ? "Sell" : "Buy"} · you have ${money(m, p)} ${esc(currency(m))}</div>`;
    ui.panel("dialogue", head + (rows.join("") || "<div>Nothing to sell</div>"));
    ui.prompt(`1-9: ${selling ? "sell" : "buy"}${more}${shop.buys === false ? "" : ` · S: ${selling ? "buy" : "sell"}`} · E: leave`);
  };
  const happen = (h: Happening) => {
    const r = advance(m, p, h);
    if (JSON.stringify(r.progress) === JSON.stringify(p)) return;
    p = r.progress;
    inside.clear(); // what the player stands next to may count now
    r.notes.forEach((n) => ui.toast(n));
    save(p);
    redraw();
  };

  const show = (node: DialogueNode | undefined) => {
    if (!talking || !node) return close();
    talking.node = node;
    const choices = choicesOf(node, p);
    ui.panel("dialogue", `<b>${esc(node.speaker)}</b><div>${esc(node.text)}</div>` + choices.map((c, i) => `<div>${i + 1}. ${esc(c.text)}</div>`).join(""));
    const browse = shopOf(m, talking.who.id) ? " · B: browse wares" : "";
    ui.prompt((choices.length ? "1-9: answer · " : "") + "E: leave" + browse);
  };
  const close = () => {
    if (talking) game.mode = talking.before;
    talking = null;
    shopping = null;
    ui.panel("dialogue", null);
    ui.prompt(null);
  };
  const talk = (who: Instance) => {
    happen({ talk: who.id });
    const d = dialogueOf(m, who);
    const node = d && startNode(d, p);
    const shop = shopOf(m, who.id);
    if ((!d || !node) && !shop) return ui.toast(`${who.name} has nothing to say.`);
    talking = { who, node: node ?? { id: "", speaker: who.name, text: "", choices: [] }, before: game.mode };
    game.mode = "dialogue";
    if (node) show(node);
    else ((shopping = { shop: shop!, selling: false, page: 0 }), wares());
  };

  redraw();
  return {
    get flags() {
      return [...p.flags];
    },
    get talking() {
      return talking?.who.id ?? null;
    },
    emit: (event) => happen({ event }),
    update() {
      if (talking && shopping) {
        const { shop, selling } = shopping;
        const all = tradeList();
        const list = onPage(all);
        const pick = list.findIndex((_, i) => game.input.pressed(`Digit${i + 1}`));
        if (game.input.pressed("KeyE") || game.input.pressed("Escape")) close();
        else if (game.input.pressed("KeyS") && shop.buys !== false) Object.assign(shopping, { selling: !selling, page: 0 });
        else if (game.input.pressed("KeyN") && all.length > PAGE) shopping.page = (shopping.page + 1) % Math.ceil(all.length / PAGE);
        else if (pick >= 0) {
          const t = selling ? sell(m, p, shop, list[pick]) : buy(m, p, shop, list[pick]);
          commit(t.progress, t.note);
        }
        if (shopping) wares();
        return;
      }
      if (talking) {
        const shop = shopOf(m, talking.who.id);
        if (shop && game.input.pressed("KeyB")) return ((shopping = { shop, selling: false, page: 0 }), wares());
        const choices = choicesOf(talking.node, p);
        const pick = choices.findIndex((_, i) => game.input.pressed(`Digit${i + 1}`));
        if (game.input.pressed("KeyE") || game.input.pressed("Escape")) close();
        else if (pick >= 0) {
          const c = choices[pick];
          happen({ flags: c.sets ?? [], talk: talking.who.id }); // a quest the answer unlocks starts now
          show(c.next ? talking.node && dialogueOf(m, talking.who)?.nodes.find((n) => n.id === c.next) : undefined);
        }
        return;
      }
      if (game.mode !== lastMode && game.mode !== "walking" && game.mode !== "dialogue") happen({ use: game.mode });
      lastMode = game.mode;
      if (game.input.pressed("KeyI")) ((bagOpen = !bagOpen), redraw());
      const at = game.player?.object.position;
      if (leaving || !at || game.mode !== "walking") return ui.prompt(leaving ? "Travelling…" : null);
      if (performance.now() - kept > KEEP_MS) {
        kept = performance.now();
        const spot = [at.x, at.y, at.z].map((v) => Math.round(v * 100) / 100) as [number, number, number];
        const [x, , z] = p.at ?? [Infinity, 0, Infinity];
        if (p.map !== game.zone.id || Math.hypot(spot[0] - x, spot[2] - z) > 1) ((p = { ...p, map: game.zone.id, at: spot }), save(p, true));
      }
      let nearest: Instance | undefined;
      let best = TALK;
      for (const [id, e] of Object.entries(game.entities)) {
        const d = e.object.position.distanceTo(at);
        const t = e.instance.type;
        if (t === "hero" || !e.object.visible) continue;
        const near = t === "area" ? AREA : NEAR;
        if (d < near && !inside.has(id)) (inside.add(id), happen({ near: id }));
        else if (d >= near + 1) inside.delete(id);
        if ((t === "npc" || t === "creature") && d < best && (dialogueOf(m, e.instance) || shopOf(m, id) || offers(m, p).has(id) || goals(m, p).has(id))) [nearest, best] = [e.instance, d];
      }
      let door: Instance | undefined;
      let closest = Infinity;
      for (const e of Object.values(game.entities)) {
        const to = e.instance.leads_to;
        const d = Math.hypot(e.object.position.x - at.x, e.object.position.z - at.z);
        if (to && to !== game.zone.id && e.object.visible && d < e.width / 2 + NEAR && d < closest) [door, closest] = [e.instance, d];
      }
      const there = door && m.zones.find((z) => z.id === door.leads_to);
      ui.prompt(nearest ? `E: talk to ${nearest.name}` : there ? `E: go to ${there.name}` : null);
      if (nearest && game.input.pressed("KeyE")) talk(nearest);
      else if (there && game.input.pressed("KeyE")) {
        leaving = true;
        p = { ...p, map: there.id, at: arrival(m, there.id, game.zone.id) };
        save(p);
        travel(there.id);
      }
    },
    state: () => ({ ...p, talking: talking?.who.id ?? null, shopping: shopping?.shop.id ?? null }),
    get money() {
      return money(m, p);
    },
    owns: (good) => count(p, good) > 0,
    count: (good) => count(p, good),
    give: (good, n = 1) => commit(give(p, good, Math.max(0, n))),
    take: (good, n = 1) => commit(give(p, good, -Math.max(0, n))),
    earn: (amount) => commit(earn(m, p, amount)),
    pay(amount) {
      const paid = pay(m, p, amount);
      if (paid) commit(paid);
      return paid !== null;
    },
  };
}
