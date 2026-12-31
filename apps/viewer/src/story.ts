/**
 * The fixed story system: talking, dialogue choices, the quest log, objective markers and collected items, run
 * from the world data by the rules in quests.ts. Every game gets it; generated modules only report events
 * with `game.story.emit(name)` and can read `game.story.flags`. While a conversation is open, game.mode is
 * "dialogue", so the player's controls stay still.
 */
import * as THREE from "three";
import type { DialogueNode, Instance } from "./manifest";
import { advance, choicesOf, collected, dialogueOf, fresh, goals, type Happening, objective, offers, type Progress, startNode } from "./quests";
import type { Shared, Ui } from "./runtime";

const TALK = 3; // metres
const NEAR = 2.5;
const AREA = 12; // reaching a named area counts within this
const esc = (s: string) => s.replace(/[&<>"]/g, (c) => `&#${c.charCodeAt(0)};`);

export interface Story {
  readonly flags: string[];
  readonly talking: string | null; // who the player is talking to
  emit(event: string): void;
  update(): void;
  state(): unknown;
}

export function startStory(game: Shared, ui: Ui, saved: Progress | null, save: (p: Progress) => void): Story {
  const m = game.manifest;
  // settled against this build: a quest shortened since the save finishes instead of pointing past its steps
  const settled = saved?.quests && saved.flags ? advance(m, saved, {}) : { progress: fresh(), notes: [] };
  let p: Progress = settled.progress;
  settled.notes.forEach((n) => ui.toast(n));
  let talking: { who: Instance; node: DialogueNode; before: string } | null = null;
  let lastMode = game.mode;
  const inside = new Set<string>();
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
    ui.panel("quests", active.length ? "<b>Quests</b>" + active.map((q) => `<div>${esc(q.title)}: ${esc(objective(m, q, p))}</div>`).join("") : null);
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
    ui.prompt(choices.length ? "1-9: answer · E: leave" : "E: leave");
  };
  const close = () => {
    if (talking) game.mode = talking.before;
    talking = null;
    ui.panel("dialogue", null);
    ui.prompt(null);
  };
  const talk = (who: Instance) => {
    happen({ talk: who.id });
    const d = dialogueOf(m, who);
    const node = d && startNode(d, p);
    if (!d || !node) return ui.toast(`${who.name} has nothing to say.`);
    talking = { who, node, before: game.mode };
    game.mode = "dialogue";
    show(node);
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
      if (talking) {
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
      const at = game.player?.object.position;
      if (!at || game.mode !== "walking") return ui.prompt(null);
      let nearest: Instance | undefined;
      let best = TALK;
      for (const [id, e] of Object.entries(game.entities)) {
        const d = e.object.position.distanceTo(at);
        const t = e.instance.type;
        if (t === "hero" || !e.object.visible) continue;
        const near = t === "area" ? AREA : NEAR;
        if (d < near && !inside.has(id)) (inside.add(id), happen({ near: id }));
        else if (d >= near + 1) inside.delete(id);
        if ((t === "npc" || t === "creature") && d < best && (dialogueOf(m, e.instance) || offers(m, p).has(id) || goals(m, p).has(id))) [nearest, best] = [e.instance, d];
      }
      ui.prompt(nearest ? `E: talk to ${nearest.name}` : null);
      if (nearest && game.input.pressed("KeyE")) talk(nearest);
    },
    state: () => ({ ...p, talking: talking?.who.id ?? null }),
  };
}
