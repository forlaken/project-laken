import { KeyboardControls } from "@react-three/drei";
import { Canvas } from "@react-three/fiber";
import { Physics } from "@react-three/rapier";
import { Suspense, useEffect, useMemo, useRef, useState } from "react";
import { loadManifest, type Instance, type Manifest, type Mechanic, type Point } from "./manifest";
import { Player, type Pose } from "./Player";
import { DialogueBox, QuestLog, QuestTracker, type Talk } from "./QuestPanels";
import { GameFrame } from "./GameFrame";
import { dialogueOf, goals, meet, offers, type Progress } from "./quests";
import { loadMechanic, type Step } from "./sandbox";
import { groundsOf } from "./terrain";
import { ZoneScene } from "./World";
import { WorldMap } from "./WorldMap";

const KEYS = [
  { name: "forward", keys: ["KeyW"] },
  { name: "back", keys: ["KeyS"] },
  { name: "left", keys: ["KeyA"] },
  { name: "right", keys: ["KeyD"] },
  { name: "lookUp", keys: ["ArrowUp"] },
  { name: "lookDown", keys: ["ArrowDown"] },
  { name: "lookLeft", keys: ["ArrowLeft"] },
  { name: "lookRight", keys: ["ArrowRight"] },
  { name: "run", keys: ["ShiftLeft", "ShiftRight"] },
  { name: "jump", keys: ["Space"] },
];

const TALK_RANGE = 4; // metres within which E talks to someone
const REACH = 6; // metres within which a quest target counts as found
const AREA_REACH = 25; // the same for a target that is an area

/** Quest progress is the player's, saved in this browser per project, so it survives new world versions. */
// Per world version: a new version may change a quest's target or giver, so its progress starts over.
const progressKey = (m: Manifest) => `laken:quests:${m.project_id}:v${m.world_version}`;

/** A spot the player can be sent to: `visit` changes on every trip so the player respawns. */
interface Spot {
  zoneId: string;
  position: Point;
  visit: number;
}

interface Place {
  id: string;
  label: string;
  zoneId: string;
  position: Point;
}

/** Where the "Go to" menu can send the player: every area, or a zone's spawn when it has no areas. */
function placesOf(m: Manifest): Place[] {
  return m.zones.flatMap((z) => {
    const areas = m.instances.filter((i) => i.zone_id === z.id && i.type === "area");
    const prefix = m.zones.length > 1 ? `${z.name} · ` : "";
    return areas.length
      ? areas.map((a) => ({ id: a.id, label: prefix + a.name, zoneId: z.id, position: a.position }))
      : [{ id: `zone:${z.id}`, label: z.name, zoneId: z.id, position: z.spawn }]; // zone ids may repeat area ids
  });
}

/** The requests for a mechanic that couldn't be built, and why, for the HUD. */
function failedHint(m: Mechanic): string {
  return Object.entries(m.failed ?? {}).map(([request, why]) => ` · couldn't build "${request}": ${why}`).join("");
}

/** A HUD line for a mechanic: its controls, and what isn't playable yet. */
function mechanicHint(m: Mechanic, playable: boolean, on: boolean): string {
  if (m.kind === "walk") return `${m.name} · on foot: WASD move, Shift run, Space jump`;
  const controls = m.kind === "board" ? "A/D carve, W push, S brake" : `AI-built: ${m.controls || "WASD and Space"}`;
  const use = playable ? (on ? `on: ${controls}, B to switch` : "B to switch to it") : "";
  const tested = m.tested && `tuned: ${m.tested.avg_speed} m/s average, ${m.tested.top_speed} m/s top`;
  const gap = m.missing ? `${playable ? "not included yet" : "not playable yet"}: ${m.missing}` : playable ? "" : "not playable yet";
  return [m.name, use, tested, gap].filter(Boolean).join(" · ");
}

/** Loads the manifest from the URL and lets the player walk around one zone at a time. */
export function App() {
  const [manifest, setManifest] = useState<Manifest | null>(null);
  const [spot, setSpot] = useState<Spot | null>(null);
  const [error, setError] = useState("");
  const [mode, setMode] = useState(0); // B cycles through walking and each playable mechanic
  const [steps, setSteps] = useState<Record<string, Step>>({}); // generated mechanics, loaded into the sandbox
  const [progress, setProgress] = useState<Progress>({});
  const [talk, setTalk] = useState<Talk | null>(null);
  const [near, setNear] = useState<Instance | null>(null); // who E would talk to
  const [log, setLog] = useState(false); // J toggles the quest log
  const pose = useRef<Pose>({ x: 0, z: 0, yaw: 0 }).current;
  const grounds = useMemo(() => (manifest ? groundsOf(manifest) : {}), [manifest]);

  useEffect(() => {
    loadManifest()
      .then((m) => {
        setManifest(m);
        const saved = JSON.parse(localStorage.getItem(progressKey(m)) ?? "{}");
        setProgress(meet(m, saved, "", false).progress); // starts the hero's own quests
        if (m.zones[0]) setSpot({ zoneId: m.zones[0].id, position: m.zones[0].spawn, visit: 0 });
      })
      .catch((e: Error) => setError(e.message));
  }, []);

  useEffect(() => {
    for (const m of manifest?.mechanics ?? [])
      if (m.code)
        loadMechanic(m.code)
          .then((step) => setSteps((s) => ({ ...s, [m.id]: step })))
          .catch((e) => console.warn(`mechanic ${m.id} didn't load`, e));
  }, [manifest]);

  useEffect(() => {
    const toggle = (e: KeyboardEvent) => {
      if (!e.repeat && (e.code === "KeyB" || e.key.toLowerCase() === "b")) setMode((n) => n + 1); // once per press
    };
    addEventListener("keydown", toggle);
    return () => removeEventListener("keydown", toggle);
  }, []);

  useEffect(() => {
    if (manifest) localStorage.setItem(progressKey(manifest), JSON.stringify(progress));
  }, [manifest, progress]);

  /** Talking to `entity`: advances its quests and opens its dialogue. */
  const startTalk = (entity: Instance) => {
    if (!manifest) return;
    const met = meet(manifest, progress, entity.id, true);
    const d = dialogueOf(manifest, entity);
    setProgress(met.progress);
    setTalk({ entity, node: d?.nodes.find((n) => n.id === d.start_node) ?? null, notes: met.notes });
    document.exitPointerLock(); // free the mouse so replies can be clicked
  };
  /** Picks reply `n` (from 0): follows it to its next line, or ends the conversation. */
  const choose = (n: number) => {
    if (!manifest || !talk) return;
    const choice = talk.node?.choices[n];
    if (!choice && (n > 0 || talk.node?.choices.length)) return; // no such reply
    const next = choice?.next && dialogueOf(manifest, talk.entity)?.nodes.find((x) => x.id === choice.next);
    setTalk(next ? { ...talk, node: next, notes: [] } : null);
  };

  // Every 0.2 s: who is close enough to talk to, which quest targets were reached, and whether the player walked off.
  useEffect(() => {
    if (!manifest || !spot) return;
    const givers = new Set(manifest.quests?.map((q) => q.giver));
    const here = manifest.instances.filter((i) => i.zone_id === spot.zoneId && i.type !== "hero");
    const talkers = here.filter((i) => i.type === "npc" || givers.has(i.id) || dialogueOf(manifest, i));
    const wanted = here.filter((i) => goals(manifest, progress).has(i.id));
    const dist = (i: Instance) => Math.hypot(i.position[0] - pose.x, i.position[2] - pose.z);
    const timer = setInterval(() => {
      let reached = progress;
      let moved = false;
      for (const i of wanted.filter((i) => dist(i) < (i.type === "area" ? AREA_REACH : REACH))) {
        const met = meet(manifest, reached, i.id, false); // a giver awaiting a talk changes nothing here
        if (met.notes.length) [reached, moved] = [met.progress, true];
      }
      if (moved) setProgress(reached);
      setNear(talkers.filter((i) => dist(i) < TALK_RANGE).sort((a, b) => dist(a) - dist(b))[0] ?? null);
      if (talk && dist(talk.entity) > TALK_RANGE + 2) setTalk(null);
    }, 200);
    return () => clearInterval(timer);
  }, [manifest, spot, progress, talk, pose]);

  // E talks or leaves, number keys reply, J toggles the quest log.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const key = e.key.toLowerCase();
      if (e.repeat) return;
      if (e.code === "KeyJ" || key === "j") setLog((o) => !o);
      else if (e.code === "KeyE" || key === "e") talk ? setTalk(null) : near && startTalk(near);
      else if (talk && e.code === "Escape") setTalk(null);
      else if (talk && /^[1-9]$/.test(e.key)) choose(Number(e.key) - 1);
    };
    addEventListener("keydown", onKey);
    return () => removeEventListener("keydown", onKey);
  });

  if (error) return <div className="msg">{error}</div>;
  if (!manifest) return <div className="msg">Loading…</div>;
  // Worlds generated with games on (LAKEN_GENERATED_GAME) play in the game viewer; ?classic=1 opens this one.
  if (manifest.game && !new URLSearchParams(location.search).has("classic")) return <GameFrame manifest={manifest} />;
  const zone = manifest.zones.find((z) => z.id === spot?.zoneId);
  if (!spot || !zone) return <div className="msg">This world has no zones.</div>;
  // The player stands in for the hero, so the hero isn't drawn twice.
  const instances = manifest.instances.filter((i) => i.zone_id === zone.id && i.type !== "hero");
  const places = placesOf(manifest);
  const playable = manifest.mechanics?.filter((m) => m.kind === "board" || steps[m.id]) ?? [];
  const current = playable[(mode % (playable.length + 1)) - 1]; // undefined while walking
  const walk = manifest.mechanics?.find((m) => m.kind === "walk"); // tunes on-foot movement
  const chatHref = (id: string) => `/?${new URLSearchParams({ project: manifest.project_id, chat: `entity-${id}` })}`;
  const marks = Object.fromEntries([
    ...[...offers(manifest, progress)].map((id) => [id, "!"]), // offers a quest
    ...[...goals(manifest, progress)].map((id) => [id, "?"]), // where a quest sends the player
  ]);
  const goTo = (id: string) => {
    const place = places.find((p) => p.id === id);
    if (place) setSpot({ zoneId: place.zoneId, position: place.position, visit: spot.visit + 1 });
  };

  return (
    <KeyboardControls map={KEYS}>
      <div style={{ height: "100%" }} onClick={(e) => e.currentTarget.querySelector("canvas")?.requestPointerLock()}>
        <Canvas camera={{ fov: 60, near: 0.1, far: 2000 }}>
          <Suspense fallback={null}>
            <Physics timeStep="vary">
              <ZoneScene key={zone.id} zone={zone} ground={grounds[zone.id]} instances={instances} marks={marks} />
              <Player key={spot.visit} spawn={spot.position} ground={grounds[zone.id]} pose={pose} walk={walk} board={current?.kind === "board" ? current : undefined} step={current && steps[current.id]} gear={current} />
            </Physics>
          </Suspense>
        </Canvas>
      </div>
      <WorldMap zone={zone} ground={grounds[zone.id]} instances={instances} marks={marks} pose={pose} onGo={goTo} chatHref={chatHref} />
      {near && !talk && <div className="prompt">E: Talk to {near.name}</div>}
      {talk && <DialogueBox talk={talk} onChoose={choose} />}
      {log && <QuestLog m={manifest} progress={progress} onReset={() => setProgress(meet(manifest, {}, "", false).progress)} />}
      <div className="hud">
        <b>World v{manifest.world_version}</b> · {zone.name}
        {/* Blur after choosing, so arrow keys turn the camera instead of picking another place. */}
        <select value="" onChange={(e) => (goTo(e.target.value), e.target.blur())}>
          <option value="" disabled>
            Go to…
          </option>
          {places.map((p) => (
            <option key={p.id} value={p.id}>
              {p.label}
            </option>
          ))}
        </select>
        {manifest.mechanics?.map((m) => <div key={m.id}>{mechanicHint(m, playable.includes(m), m === current)}{failedHint(m)}</div>)}
        <QuestTracker m={manifest} progress={progress} />
        {manifest.translation_problems?.map((p) => <div key={p} className="note">{p}</div>)}
        {manifest.game?.problem && <div className="note">The generated game isn't ready: {manifest.game.problem}</div>}
        <div>Click or arrows to look around · WASD move · Shift run · Space jump · E talk · J quests · M map · Esc frees the mouse</div>
      </div>
    </KeyboardControls>
  );
}
