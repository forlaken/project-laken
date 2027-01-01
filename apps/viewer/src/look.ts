/**
 * How the world looks until real models exist.
 *
 * Placeholder sizes follow the asset contract every generated model will be normalized to:
 * metres, Y-up, facing +Z, pivot at the base centre. A model can then replace its placeholder 1:1.
 */
import type { Instance, Look, Zone } from "./manifest";

export const GROUND: Record<string, string> = {
  forest: "#4f7d3a",
  meadow: "#7fae4e",
  desert: "#d8b26e",
  snow: "#e8eef2",
  swamp: "#5a6b3c",
  coast: "#d9c58f",
  mountain: "#7d7a72",
  cave: "#4a4540",
  village: "#8aa05a",
};

/** Sky colour and sun strength for a sky preset; presets are free text, so match on keywords. */
export function skyFor(preset: string): { color: string; light: number } {
  if (/night/.test(preset)) return { color: "#1b2440", light: 0.4 };
  if (/dusk|sunset|dawn/.test(preset)) return { color: "#f0a37a", light: 0.9 };
  if (/overcast|fog|storm|rain/.test(preset)) return { color: "#a9b4bf", light: 0.8 };
  return { color: "#8ec9ff", light: 1.4 };
}

export interface Shape {
  kind: "capsule" | "box";
  height: number;
  width: number;
  color: string;
  building?: boolean; // drawn as walls, a roof and a door on its front (+Z), in the same box
}

/** Places people go inside, by name: an inn or a shop reads as a house, a well or a statue stays a block. */
const BUILDING =
  /\b(inn|tavern|pub|shop|store|market|stall|house|home|hall|cottage|cabin|hut|lodge|smithy|forge|bakery|mill|barn|stable|church|temple|chapel|shrine|school|library|guild|bank|office|station|workshop|warehouse|manor|castle|keep|fort|barracks|clinic|hospital|apothecary|hotel|cafe|restaurant|bar)s?\b/i;

type Solid = Exclude<Instance["type"], "area">;

const SHAPES: Record<Solid, Omit<Shape, "kind">> = {
  hero: { height: 1.8, width: 0.7, color: "#3b82f6" },
  npc: { height: 1.8, width: 0.7, color: "#f59e0b" },
  creature: { height: 1.2, width: 0.9, color: "#ef4444" },
  landmark: { height: 4, width: 3, color: "#a8a29e" },
  item: { height: 0.5, width: 0.5, color: "#eab308" },
  prop: { height: 1, width: 1, color: "#a16207" },
};

export function shapeFor(instance: Instance): Shape {
  const shape: Shape = { kind: instance.placeholder === "capsule" ? "capsule" : "box", ...SHAPES[instance.type as Solid] };
  if (instance.type === "landmark" && shape.kind === "box" && BUILDING.test(`${instance.name} ${instance.asset_query ?? ""}`)) shape.building = true;
  return shape;
}

/** A zone's colours and light: the translation stage's, or ones made from its biome and sky preset. */
export function lookOf(zone: Zone): Look {
  if (zone.look) return zone.look;
  const sky = skyFor(zone.sky_preset);
  const ground = GROUND[zone.biome] ?? "#7a7a7a";
  return { ground, snow: "#f4f7fb", snow_line: null, water: "#3b7ea1", road: "#8b7355", sky: sky.color, sun: sky.light, sun_azimuth: 135, sun_elevation: 45, fog: 0 };
}
