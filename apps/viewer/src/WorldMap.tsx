import { useEffect, useMemo, useState } from "react";
import { shapeFor } from "./look";
import type { Instance, Zone } from "./manifest";
import type { Pose } from "./Player";
import { colourAt, heightAt, type Ground } from "./terrain";

const PIXELS = 128; // terrain shading resolution per side

/** The ground in its colours (water, roads, snow), lighter on hills and darker in hollows, north (-Z) up. */
function shade(ground: Ground): string {
  const canvas = document.createElement("canvas");
  canvas.width = canvas.height = PIXELS;
  const ctx = canvas.getContext("2d")!;
  const img = ctx.createImageData(PIXELS, PIXELS);
  const { size, height_scale } = ground.terrain;
  for (let row = 0; row < PIXELS; row++) {
    for (let col = 0; col < PIXELS; col++) {
      const x = ((col + 0.5) / PIXELS - 0.5) * size, z = ((row + 0.5) / PIXELS - 0.5) * size;
      const h = heightAt(ground, x, z);
      const light = 0.7 + (0.5 * h) / (height_scale || 1);
      const hex = colourAt(ground, x, z, h);
      const rgb = [1, 3, 5].map((i) => light * parseInt(hex.slice(i, i + 2), 16));
      img.data.set([...rgb, 255], 4 * (row * PIXELS + col));
    }
  }
  ctx.putImageData(img, 0, 0);
  return canvas.toDataURL();
}

/**
 * Top-down map of one zone, toggled with M: the coloured, shaded terrain, every area (click one to go there),
 * a dot per character or object (ringed when a quest points to it), and an arrow for the player pointing where the camera looks.
 * Each area links to its own chat with the Creative Director.
 */
export function WorldMap({ zone, ground, instances, marks, pose, onGo, chatHref }: {
  zone: Zone;
  ground: Ground;
  instances: Instance[];
  marks: Record<string, string>; // quest markers by entity id, see ZoneScene
  pose: Pose;
  onGo: (id: string) => void;
  chatHref: (id: string) => string; // the chat page URL for an area's topic chat
}) {
  const [open, setOpen] = useState(false);
  const [, redraw] = useState(0);
  const image = useMemo(() => shade(ground), [ground]);

  useEffect(() => {
    const toggle = (e: KeyboardEvent) => {
      if (e.code !== "KeyM" && e.key.toLowerCase() !== "m") return; // the M key, or the letter M on any layout
      document.exitPointerLock(); // free the mouse so areas can be clicked
      setOpen((o) => !o);
    };
    addEventListener("keydown", toggle);
    return () => removeEventListener("keydown", toggle);
  }, []);
  useEffect(() => {
    if (!open) return;
    const timer = setInterval(() => redraw((n) => n + 1), 100); // follow the player while open
    return () => clearInterval(timer);
  }, [open]);
  if (!open) return null;

  const half = zone.terrain.size / 2;
  const u = zone.terrain.size / 100; // marker size, so markers look the same on any map size
  const areas = instances.filter((i) => i.type === "area");
  const things = instances.filter((i) => i.type !== "area");
  return (
    <div className="map">
      <svg viewBox={`${-half} ${-half} ${2 * half} ${2 * half}`}>
        <image href={image} x={-half} y={-half} width={2 * half} height={2 * half} preserveAspectRatio="none" />
        {things.map((i) => (
          <circle key={i.id} cx={i.position[0]} cy={i.position[2]} r={0.6 * u} fill={shapeFor(i).color}>
            <title>{i.name}</title>
          </circle>
        ))}
        {instances
          .filter((i) => marks[i.id])
          .map((i) => (
            <circle key={i.id} className="map-goal" cx={i.position[0]} cy={i.position[2]} r={2.2 * u} strokeWidth={0.5 * u} />
          ))}
        {areas.map((a) => (
          <g key={a.id} className="map-area" onClick={() => (onGo(a.id), setOpen(false))}>
            <circle cx={a.position[0]} cy={a.position[2]} r={1.5 * u} strokeWidth={0.4 * u} />
            <text x={a.position[0]} y={a.position[2] - 2.5 * u} fontSize={3.5 * u} strokeWidth={0.6 * u}>
              {a.name}
            </text>
            <a href={chatHref(a.id)} target="laken-chat" onClick={(e) => e.stopPropagation()}>
              <text className="map-chat" x={a.position[0]} y={a.position[2] + 4.5 * u} fontSize={2.5 * u} strokeWidth={0.5 * u}>
                open chat
              </text>
            </a>
          </g>
        ))}
        <path
          className="map-player"
          d={`M0 ${-2.5 * u} L${1.5 * u} ${1.5 * u} L0 ${0.6 * u} L${-1.5 * u} ${1.5 * u}Z`}
          transform={`translate(${pose.x} ${pose.z}) rotate(${(-pose.yaw * 180) / Math.PI})`}
          strokeWidth={0.3 * u}
        />
      </svg>
      <div>{zone.name} · M closes the map · click an area to go there, or its chat link to tune it</div>
    </div>
  );
}
