/**
 * Quest progress: pure rules shared by the viewer and its tests.
 *
 * Every quest follows the same loop: talking to its giver starts it (once its prerequisites are done),
 * reaching or talking to its target marks it reached, and talking to the giver again finishes it. Quests the
 * hero gives are the player's own goals: they start by themselves and finish as soon as the target is reached.
 */
import type { Dialogue, Instance, Manifest, Quest } from "./manifest";

export type QuestState = "active" | "reached" | "done";
/** Each started quest's state, by quest id; quests not in it haven't started. */
export type Progress = Record<string, QuestState>;

/** Quests whose prerequisites are done but haven't started. */
function available(quests: Quest[], p: Progress): Quest[] {
  return quests.filter((q) => !p[q.id] && q.prerequisites.every((pre) => p[pre] === "done"));
}

/**
 * Progress after the player meets entity `id`: `talked` when they talked to it, otherwise they only came
 * close. Returns the new progress and a line for each quest that changed.
 */
export function meet(m: Manifest, before: Progress, id: string, talked: boolean): { progress: Progress; notes: string[] } {
  const quests = m.quests ?? [];
  const hero = m.instances.find((i) => i.type === "hero")?.id;
  const gives = (q: Quest) => q.giver === hero || (talked && q.giver === id);
  const p = { ...before };
  const notes: string[] = [];
  for (let changed = true; changed; ) {
    changed = false;
    const set = (q: Quest, state: QuestState, note: string) => {
      p[q.id] = state;
      notes.push(`${note}: ${q.title}`);
      changed = true;
    };
    for (const q of quests) {
      if (p[q.id] === "active" && (q.target_entity === id || q.target_entity === hero)) set(q, "reached", "Objective done");
      if (p[q.id] === "reached" && gives(q)) set(q, "done", "Quest complete");
    }
    for (const q of available(quests, p)) if (gives(q)) set(q, "active", "Quest started");
  }
  return { progress: p, notes };
}

/** What to do next for a started quest, naming entities as the player sees them. */
export function objective(m: Manifest, q: Quest, p: Progress): string {
  const name = (id: string) => m.instances.find((i) => i.id === id)?.name ?? id;
  if (p[q.id] === "active") return `Find ${name(q.target_entity)}`;
  if (p[q.id] === "reached") return `Return to ${name(q.giver)}`;
  return "Done";
}

/** Entities the player should head to: active quests' targets and the givers of reached quests. */
export function goals(m: Manifest, p: Progress): Set<string> {
  return new Set((m.quests ?? []).flatMap((q) => (p[q.id] === "active" ? [q.target_entity] : p[q.id] === "reached" ? [q.giver] : [])));
}

/** Givers with a quest to offer right now. */
export function offers(m: Manifest, p: Progress): Set<string> {
  return new Set(available(m.quests ?? [], p).map((q) => q.giver));
}

/** The dialogue graph `entity` speaks: the one it names, else one written for it. */
export function dialogueOf(m: Manifest, entity: Instance): Dialogue | undefined {
  return m.dialogues?.find((d) => d.id === entity.dialogue_graph_id) ?? m.dialogues?.find((d) => d.entity_id === entity.id);
}

/**
 * Plays every quest headlessly, as the generation job's quest check (see quests.mjs): talks to every entity
 * in turn until nothing changes. Returns one problem per quest left unfinished, per quest that ends the moment
 * it starts (its giver is its target), and per quest giver with no dialogue; empty when every quest plays well.
 */
export function checkQuests(m: Manifest): string[] {
  let p = meet(m, {}, "", false).progress;
  for (let changed = true; changed; ) {
    changed = false;
    for (const i of m.instances) {
      const met = meet(m, p, i.id, true);
      if (met.notes.length) [p, changed] = [met.progress, true];
    }
  }
  const find = (id: string) => m.instances.find((i) => i.id === id);
  const why = (q: Quest) =>
    !find(q.giver) ? `its giver ${q.giver} isn't in the world`
    : !find(q.target_entity) ? `its target ${q.target_entity} isn't in the world`
    : "a quest it needs first can't be finished";
  const unfinished = (m.quests ?? []).filter((q) => p[q.id] !== "done").map((q) => `${q.title} can't be finished: ${why(q)}`);
  const instant = (m.quests ?? []).filter((q) => q.giver === q.target_entity).map((q) => `${q.title} ends as soon as it starts: its giver is also its target`);
  const givers = [...new Set((m.quests ?? []).map((q) => find(q.giver)))];
  const silent = givers.filter((g) => g && g.type !== "hero" && !dialogueOf(m, g)).map((g) => `${g!.name} gives a quest but has no dialogue`);
  return [...unfinished, ...instant, ...silent];
}
