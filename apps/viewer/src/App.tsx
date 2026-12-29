import { KeyboardControls } from "@react-three/drei";
import { Canvas } from "@react-three/fiber";
import { Physics } from "@react-three/rapier";
import { Suspense, useEffect, useMemo, useRef, useState } from "react";
import { loadManifest, type Manifest, type Mechanic, type Point } from "./manifest";
import { Player, type Pose } from "./Player";
import type { Ground } from "./terrain";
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

/** Each zone's ground, gentle at its spawn and areas. Built once per manifest so colliders stay put. */
function groundsOf(m: Manifest): Record<string, Ground> {
  return Object.fromEntries(
    m.zones.map((z) => {
      const areas = m.instances.filter((i) => i.zone_id === z.id && i.type === "area").map((a) => a.position);
      return [z.id, { terrain: z.terrain, flats: [z.spawn, ...areas] }];
    }),
  );
}

/** A HUD line for a mechanic: its controls, and what isn't playable yet. */
function mechanicHint(m: Mechanic, riding: boolean): string {
  const use = m.kind === "board" ? (riding ? "riding: A/D carve, W push, S brake, B to walk" : "B to ride") : "";
  const gap = m.missing ? `not playable yet: ${m.missing}` : m.kind ? "" : "not playable yet";
  return [m.name, use, gap].filter(Boolean).join(" · ");
}

/** Loads the manifest from the URL and lets the player walk around one zone at a time. */
export function App() {
  const [manifest, setManifest] = useState<Manifest | null>(null);
  const [spot, setSpot] = useState<Spot | null>(null);
  const [error, setError] = useState("");
  const [riding, setRiding] = useState(false);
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
    const toggle = (e: KeyboardEvent) => {
      if (!e.repeat && (e.code === "KeyB" || e.key.toLowerCase() === "b")) setRiding((r) => !r); // once per press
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
  const board = manifest.mechanics?.find((m) => m.kind === "board");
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
              <Player key={spot.visit} spawn={spot.position} ground={grounds[zone.id]} pose={pose} board={riding ? board : undefined} />
            </Physics>
          </Suspense>
        </Canvas>
      </div>
      <WorldMap zone={zone} ground={grounds[zone.id]} instances={instances} pose={pose} onGo={goTo} />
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
        {manifest.mechanics?.map((m) => <div key={m.id}>{mechanicHint(m, riding)}</div>)}
        <div>Click or arrows to look around · WASD move · Shift run · Space jump · M map · Esc frees the mouse</div>
      </div>
    </KeyboardControls>
  );
}
