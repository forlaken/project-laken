/**
 * Quest and dialogue rules: pure functions shared by the fixed story system (story.ts), the quest check
 * (quests.mjs) and the tests. Quests are world data; no game code is generated for them.
 *
 * A quest starts when the player talks to its giver, once its prerequisites are done and its required flags
 * are set (quests the hero gives start by themselves). Its steps are done in order: talk to or reach an
 * entity, collect items by walking over them, start a mechanic, or an event a mechanic reports. Then the
 * player returns to the giver (unless return_to_giver is false or the hero gave it), which completes it, sets
 * its flags and gives its reward. Dialogue choices can set flags, and flags pick what an NPC says.
 */
import type { Dialogue, DialogueChoice, DialogueNode, Instance, Manifest, Quest, QuestStep, Whereabouts } from "./manifest";

export interface QuestProgress {
  step: number; // index of the current step; steps.length once they're all done
  state: "active" | "returning" | "done";
  got: string[]; // items collected for the current step
}
/** Quest progress, money and bag, and where the player is (saved on travel and now and then while walking). */
export interface Progress extends Whereabouts {
  quests: Record<string, QuestProgress>; // started quests only
  flags: string[];
  money?: number; // unset until the first purchase or reward: the economy's start_money
  bag?: Record<string, number>; // good id -> how many
}
/** Something the player did: talked to or came near an entity, started a mechanic, or a module's event. */
export interface Happening {
  talk?: string;
  near?: string;
  use?: string;
  event?: string;
  flags?: string[]; // set by a dialogue choice
  goods?: string[]; // came to own these (bought or given); sets owns_<id>
}

export const fresh = (): Progress => ({ quests: {}, flags: [] });

export function stepsOf(q: Quest): QuestStep[] {
  if (q.steps?.length) return q.steps;
  return q.target_entity ? [{ kind: "reach", target: q.target_entity }] : [];
}

export const money = (m: Manifest, p: Progress) => p.money ?? m.economy?.start_money ?? 0;
const heroOf = (m: Manifest) => m.instances.find((i) => i.type === "hero")?.id;
const has = (p: Progress, flags: string[] = []) => flags.every((f) => p.flags.includes(f));

/** Quests whose prerequisites and flags are met but haven't started. */
export function available(m: Manifest, p: Progress): Quest[] {
  return (m.quests ?? []).filter(
    (q) => !p.quests[q.id] && q.prerequisites.every((pre) => p.quests[pre]?.state === "done") && has(p, q.requires),
  );
}

function stepDone(s: QuestStep, qp: QuestProgress, h: Happening): boolean {
  switch (s.kind) {
    case "talk":
      return h.talk === s.target;
    case "reach":
      return h.near === s.target || h.talk === s.target;
    case "collect": {
      const item = h.near ?? h.talk;
      if (item && s.items?.includes(item) && !qp.got.includes(item)) qp.got.push(item);
      return (s.items ?? []).every((i) => qp.got.includes(i));
    }
    case "use":
      return h.use === s.target;
    case "event":
      return h.event === s.target;
  }
}

/** Progress after `h`, and a line for each change ("Quest started: ..."). */
export function advance(m: Manifest, before: Progress, h: Happening): { progress: Progress; notes: string[] } {
  const p: Progress = { ...before, quests: structuredClone(before.quests), flags: [...before.flags] };
  if (before.bag) p.bag = { ...before.bag };
  const notes: string[] = [];
  const hero = heroOf(m);
  for (const f of [...(h.flags ?? []), ...(h.goods ?? []).map((g) => `owns_${g}`)]) if (!p.flags.includes(f)) p.flags.push(f);
  for (let changed = true, first = true; changed; first = false) {
    changed = false;
    for (const q of available(m, p)) {
      if (q.giver !== hero && h.talk !== q.giver) continue;
      p.quests[q.id] = { step: 0, state: "active", got: [] };
      notes.push(`Quest started: ${q.title}`);
      changed = true;
    }
    for (const q of m.quests ?? []) {
      const qp = p.quests[q.id];
      if (!qp || qp.state === "done") continue;
      const steps = stepsOf(q);
      if (qp.state === "active" && first && qp.step < steps.length && stepDone(steps[qp.step], qp, h)) {
        qp.step++;
        qp.got = [];
        changed = true;
        if (qp.step < steps.length) notes.push(`Objective done: ${q.title}`);
      }
      if (qp.state === "active" && qp.step >= steps.length) {
        qp.state = q.return_to_giver === false || q.giver === hero ? "done" : "returning";
        changed = true;
        if (qp.state === "returning") notes.push(`Objective done: ${q.title}`);
      } else if (qp.state === "returning" && h.talk === q.giver) {
        qp.state = "done";
        changed = true;
      }
      if (qp.state === "done") {
        for (const f of q.sets ?? []) if (!p.flags.includes(f)) p.flags.push(f);
        if (q.reward_money) p.money = money(m, p) + q.reward_money;
        for (const g of q.reward_goods ?? []) {
          p.bag = { ...p.bag, [g]: (p.bag?.[g] ?? 0) + 1 };
          if (!p.flags.includes(`owns_${g}`)) p.flags.push(`owns_${g}`);
        }
        notes.push(`Quest complete: ${q.title}` + (q.reward ? ` (${q.reward})` : ""));
      }
    }
  }
  return { progress: p, notes };
}

const nameOf = (m: Manifest, id?: string | null) => m.instances.find((i) => i.id === id)?.name ?? id ?? "";

/** What to do next for a started quest, as the player reads it. */
export function objective(m: Manifest, q: Quest, p: Progress): string {
  const qp = p.quests[q.id];
  if (!qp || qp.state === "done") return "Done";
  if (qp.state === "returning") return `Return to ${nameOf(m, q.giver)}`;
  const s = stepsOf(q)[qp.step];
  if (s.text) return s.kind === "collect" ? `${s.text} (${qp.got.length}/${s.items?.length ?? 0})` : s.text;
  if (s.kind === "talk") return `Talk to ${nameOf(m, s.target)}`;
  if (s.kind === "reach") return `Go to ${nameOf(m, s.target)}`;
  if (s.kind === "collect") return `Collect ${(s.items ?? []).map((i) => nameOf(m, i)).join(", ")} (${qp.got.length}/${s.items?.length ?? 0})`;
  if (s.kind === "use") return `Try ${m.mechanics?.find((x) => x.id === s.target)?.name ?? s.target}`;
  return s.target ?? "";
}

/** Entities the player should head to: current steps' targets and items, and givers to return to. */
export function goals(m: Manifest, p: Progress): Set<string> {
  const out = new Set<string>();
  for (const q of m.quests ?? []) {
    const qp = p.quests[q.id];
    if (qp?.state === "returning") out.add(q.giver);
    if (qp?.state !== "active") continue;
    const s = stepsOf(q)[qp.step];
    if (s?.kind === "talk" || s?.kind === "reach") out.add(s.target!);
    if (s?.kind === "collect") (s.items ?? []).filter((i) => !qp.got.includes(i)).forEach((i) => out.add(i));
  }
  return out;
}

/** Givers with a quest to offer right now. */
export function offers(m: Manifest, p: Progress): Set<string> {
  return new Set(available(m, p).map((q) => q.giver));
}

/** Items picked up by finished collect steps (hidden from the world). */
export function collected(m: Manifest, p: Progress): Set<string> {
  const out = new Set<string>();
  for (const q of m.quests ?? []) {
    const qp = p.quests[q.id];
    if (!qp) continue;
    stepsOf(q).forEach((s, i) => {
      if (s.kind !== "collect") return;
      if (i < qp.step || qp.state !== "active") (s.items ?? []).forEach((x) => out.add(x));
      else if (i === qp.step) qp.got.forEach((x) => out.add(x));
    });
  }
  // an item a quest still has to collect stays out until that quest picks it up
  for (const q of m.quests ?? []) {
    const qp = p.quests[q.id];
    if (qp?.state === "done" || qp?.state === "returning") continue;
    stepsOf(q).forEach((s, i) => {
      if (s.kind !== "collect" || i < (qp?.step ?? 0)) return;
      for (const x of s.items ?? []) if (!(qp && i === qp.step && qp.got.includes(x))) out.delete(x);
    });
  }
  return out;
}

/** The dialogue graph `entity` speaks: the one it names, else one written for it. */
export function dialogueOf(m: Manifest, entity: Instance): Dialogue | undefined {
  return m.dialogues?.find((d) => d.id === entity.dialogue_graph_id) ?? m.dialogues?.find((d) => d.entity_id === entity.id);
}

/** Where a conversation starts: the first start_when whose flags are all set, else start_node. */
export function startNode(d: Dialogue, p: Progress): DialogueNode | undefined {
  const id = d.start_when?.find((w) => has(p, w.requires))?.node ?? d.start_node;
  return d.nodes.find((n) => n.id === id);
}

/** The choices the player can pick now. */
export function choicesOf(n: DialogueNode, p: Progress): DialogueChoice[] {
  return n.choices.filter((c) => has(p, c.requires));
}

/** Whether a reaction to `flags` has taken `i` out of the world, as npcs.ts `doing` decides it. */
export function gone(i: Instance, flags: string[]): boolean {
  const now = (i.behavior?.reactions ?? []).filter((r) => r.requires.every((f) => flags.includes(f))).at(-1);
  return !!now?.hidden;
}

const rank = (qp?: QuestProgress) => (!qp ? -1 : qp.state === "done" ? 1e6 : qp.state === "returning" ? 1e5 : qp.step * 100 + qp.got.length);

/**
 * Plays every quest headlessly, as the generation job's quest check (see quests.mjs). Talking, visiting, using
 * mechanics and firing events that set no flag are always taken, since they can't shut a path. Anything that sets a
 * flag (finishing a quest, picking a reply) can send a character away, so the check tries those in every order, up to
 * `limit` distinct states. Returns one problem per quest no order finishes and per quest giver with no dialogue.
 */
export function checkQuests(m: Manifest, limit = 2000): string[] {
  const events = (m.quests ?? []).flatMap((q) => stepsOf(q).filter((s) => s.kind === "event").map((s) => s.target!));
  // the same flags and quest progress reached in another order is the same state
  const key = (p: Progress) =>
    JSON.stringify([[...p.flags].sort(), Object.keys(p.quests).sort().map((id) => [id, p.quests[id].step, p.quests[id].state, [...p.quests[id].got].sort()])]);
  // characters a reaction has hidden can't be met
  const happenings = (p: Progress): Happening[] => [
    ...m.instances.filter((i) => !gone(i, p.flags)).flatMap((i) => [{ near: i.id }, { talk: i.id }]),
    ...(m.mechanics ?? []).map((x) => ({ use: x.id })),
    ...events.map((e) => ({ event: e })),
    ...(m.dialogues ?? [])
      .filter((d) => m.instances.some((i) => !gone(i, p.flags) && dialogueOf(m, i) === d))
      .flatMap((d) => d.nodes.flatMap((n) => choicesOf(n, p)))
      .map((c) => ({ flags: c.sets ?? [] })),
    // anything a shop sells can be bought, given time to earn the money
    ...(m.shops ?? [])
      .filter((s) => m.instances.some((i) => i.id === s.keeper && !gone(i, p.flags)))
      .flatMap((s) => s.stock.map((i) => ({ goods: [i.good] }))),
  ];
  const sets = (p: Progress, next: Progress) => next.flags.some((f) => !p.flags.includes(f));
  const settle = (start: Progress) => {
    let p = start;
    for (let changed = true; changed; ) {
      changed = false;
      for (const h of happenings(p)) {
        const next = advance(m, p, h).progress;
        if (!sets(p, next) && key(next) !== key(p)) [p, changed] = [next, true];
      }
    }
    return p;
  };
  const best: Record<string, Progress> = {};
  let widest = fresh();
  const seen = new Set<string>();
  const todo = [settle(advance(m, fresh(), {}).progress)];
  while (todo.length && seen.size < limit) {
    const p = todo.pop()!;
    if (seen.has(key(p))) continue;
    seen.add(key(p));
    if (p.flags.length >= widest.flags.length) widest = p;
    for (const q of m.quests ?? []) if (rank(p.quests[q.id]) > rank(best[q.id]?.quests[q.id])) best[q.id] = p;
    const branches = happenings(p).map((h) => advance(m, p, h).progress).filter((next) => sets(p, next));
    todo.push(...branches.reverse().map(settle));
  }
  const find = (id?: string | null) => m.instances.find((i) => i.id === id);
  const why = (q: Quest) => {
    if (!find(q.giver)) return `its giver ${q.giver} isn't in the world`;
    const p = best[q.id] ?? widest;
    const qp = p.quests[q.id];
    if (!qp) return (q.requires ?? []).some((f) => !p.flags.includes(f)) ? "a flag it requires is never set" : "a quest it needs first can't be finished";
    const s = stepsOf(q)[qp.step];
    return s ? `step ${qp.step + 1} (${s.kind} ${s.target ?? (s.items ?? []).join(", ")}) can't be done` : "it can't be handed in";
  };
  const unfinished = (m.quests ?? []).filter((q) => best[q.id]?.quests[q.id]?.state !== "done").map((q) => `${q.title} can't be finished: ${why(q)}`);
  const givers = [...new Set((m.quests ?? []).map((q) => find(q.giver)))];
  const silent = givers.filter((g) => g && g.type !== "hero" && !dialogueOf(m, g)).map((g) => `${g!.name} gives a quest but has no dialogue`);
  return [...unfinished, ...silent];
}
