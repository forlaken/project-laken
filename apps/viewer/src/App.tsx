import { KeyboardControls } from "@react-three/drei";
import { Canvas } from "@react-three/fiber";
import { Physics } from "@react-three/rapier";
import { Suspense, useEffect, useState } from "react";
import { loadManifest, type Manifest } from "./manifest";
import { Player } from "./Player";
import { ZoneScene } from "./World";

const KEYS = [
  { name: "forward", keys: ["KeyW", "ArrowUp"] },
  { name: "back", keys: ["KeyS", "ArrowDown"] },
  { name: "left", keys: ["KeyA", "ArrowLeft"] },
  { name: "right", keys: ["KeyD", "ArrowRight"] },
  { name: "run", keys: ["ShiftLeft", "ShiftRight"] },
  { name: "jump", keys: ["Space"] },
];

/** Loads the manifest from the URL and lets the player walk around one zone at a time. */
export function App() {
  const [manifest, setManifest] = useState<Manifest | null>(null);
  const [zoneId, setZoneId] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    loadManifest()
      .then((m) => {
        setManifest(m);
        setZoneId(m.zones[0]?.id ?? "");
      })
      .catch((e: Error) => setError(e.message));
  }, []);

  if (error) return <div className="msg">{error}</div>;
  if (!manifest) return <div className="msg">Loading…</div>;
  const zone = manifest.zones.find((z) => z.id === zoneId);
  if (!zone) return <div className="msg">This world has no zones.</div>;
  // The player stands in for the hero, so the hero isn't drawn twice.
  const instances = manifest.instances.filter((i) => i.zone_id === zone.id && i.type !== "hero");

  return (
    <KeyboardControls map={KEYS}>
      <div style={{ height: "100%" }} onClick={(e) => e.currentTarget.querySelector("canvas")?.requestPointerLock()}>
        <Canvas camera={{ fov: 60, near: 0.1, far: 2000 }}>
          <Suspense fallback={null}>
            <Physics timeStep="vary">
              <ZoneScene key={zone.id} zone={zone} instances={instances} />
              <Player key={zone.id} spawn={zone.spawn} terrain={zone.terrain} />
            </Physics>
          </Suspense>
        </Canvas>
      </div>
      <div className="hud">
        <b>World v{manifest.world_version}</b>
        {manifest.zones.length > 1 ? (
          <select value={zone.id} onChange={(e) => setZoneId(e.target.value)}>
            {manifest.zones.map((z) => (
              <option key={z.id} value={z.id}>
                {z.name}
              </option>
            ))}
          </select>
        ) : (
          <span> · {zone.name}</span>
        )}
        <div>Click to look around · WASD move · Shift run · Space jump · Esc frees the mouse</div>
      </div>
    </KeyboardControls>
  );
}
