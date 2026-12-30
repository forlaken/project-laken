import { KeyboardControls } from "@react-three/drei";
import { Canvas } from "@react-three/fiber";
import { Physics } from "@react-three/rapier";
import { Suspense, useEffect, useMemo, useRef, useState } from "react";
import { loadManifest, type Manifest, type Mechanic, type Point } from "./manifest";
import { Player, type Pose } from "./Player";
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

/** A HUD line for a mechanic: its controls, and what isn't playable yet. */
function mechanicHint(m: Mechanic, playable: boolean, on: boolean): string {
  if (m.kind === "walk") return `${m.name} � on foot: WASD move, Shift run, Space jump`;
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
  const pose = useRef<Pose>({ x: 0, z: 0, yaw: 0 }).current;
  const grounds = useMemo(() => (manifest ? groundsOf(manifest) : {}), [manifest]);

  useEffect(() => {
    loadManifest()
      .then((m) => {
        setManifest(m);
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

  if (error) return <div className="msg">{error}</div>;
  if (!manifest) return <div className="msg">Loading…</div>;
  const zone = manifest.zones.find((z) => z.id === spot?.zoneId);
  if (!spot || !zone) return <div className="msg">This world has no zones.</div>;
  // The player stands in for the hero, so the hero isn't drawn twice.
  const instances = manifest.instances.filter((i) => i.zone_id === zone.id && i.type !== "hero");
  const places = placesOf(manifest);
  const playable = manifest.mechanics?.filter((m) => m.kind === "board" || steps[m.id]) ?? [];
  const current = playable[(mode % (playable.length + 1)) - 1]; // undefined while walking
  const walk = manifest.mechanics?.find((m) => m.kind === "walk"); // tunes on-foot movement
  const chatHref = (id: string) => `/?${new URLSearchParams({ project: manifest.project_id, chat: `entity-${id}` })}`;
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
              <ZoneScene key={zone.id} zone={zone} ground={grounds[zone.id]} instances={instances} />
              <Player key={spot.visit} spawn={spot.position} ground={grounds[zone.id]} pose={pose} walk={walk} board={current?.kind === "board" ? current : undefined} step={current && steps[current.id]} />
            </Physics>
          </Suspense>
        </Canvas>
      </div>
      <WorldMap zone={zone} ground={grounds[zone.id]} instances={instances} pose={pose} onGo={goTo} chatHref={chatHref} />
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
        {manifest.mechanics?.map((m) => <div key={m.id}>{mechanicHint(m, playable.includes(m), m === current)}</div>)}
        <div>Click or arrows to look around · WASD move · Shift run · Space jump · M map · Esc frees the mouse</div>
      </div>
    </KeyboardControls>
  );
}
