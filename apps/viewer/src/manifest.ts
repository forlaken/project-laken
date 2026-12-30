/** Types for world_manifest.json (services/agent/src/laken_agent/manifest.py) and how to load it. */

export type Point = [number, number, number];

export interface Terrain {
  seed: number;
  size: number;
  height_scale: number;
  roughness: number;
}

/** A spot on the ground in metres from the zone centre: +x east, +z south. */
export interface XZ {
  x: number;
  z: number;
}

/** A landform on a zone's base hills, set by the translation stage; terrain.ts draws it. */
export interface Feature {
  kind: "peak" | "ridge" | "valley" | "plateau" | "cliff" | "lake" | "river" | "road";
  points: XZ[]; // one centre, or a line
  width: number; // radius, or how far a line reaches to each side
  height: number; // metres raised, lowered, or deep
  owner: string | null; // the zone or area these settings belong to
}

/** A zone's colours and light, set by the translation stage. */
export interface Look {
  ground: string;
  snow: string;
  snow_line: number | null; // ground above this height shows snow
  water: string;
  road: string;
  sky: string;
  sun: number; // strength
  sun_azimuth: number; // compass degrees the sun shines from, 0 north
  sun_elevation: number; // degrees above the horizon
  fog: number; // metres at which fog hides everything; 0 for the zone's size
}

export interface Zone {
  id: string;
  name: string;
  biome: string;
  description: string;
  sky_preset: string;
  terrain: Terrain;
  spawn: Point;
  features?: Feature[]; // missing in manifests made before the translation stage
  look?: Look | null;
}

export interface Instance {
  id: string;
  zone_id: string;
  type: "hero" | "npc" | "creature" | "prop" | "item" | "landmark" | "area"; // an area is a named place, not an object
  name: string;
  position: Point; // y is 0: the viewer puts it on the terrain
  rotation_y: number; // degrees
  asset: string | null;
  placeholder: "capsule" | "box" | "none";
  asset_query: string;
  dialogue_graph_id: string | null;
}

/** A gameplay mechanic the world wants: `kind` is the catalog mechanic that plays it (see mechanics.ts), if any. */
export interface Mechanic {
  id: string;
  name: string;
  kind: "board" | "walk" | null;
  speed: number;
  grip: number;
  jump?: number; // jump height multiplier; missing in manifests compiled before it existed
  missing: string | null;
  tested?: { avg_speed: number; top_speed: number } | null; // set by the tuning stage
  code?: string | null; // set by the building stage: a generated step(), see sandbox.ts
  controls?: string | null; // set by the building stage: how to play the generated code
  gear?: "none" | "board" | "skis" | "sled" | "wings"; // what the rider visibly uses
  gear_colour?: string;
  requests?: string[]; // changes the user asked for
  built?: string[]; // the requests the code includes
  failed?: Record<string, string>; // requests that couldn't be built, and why
}

export interface Quest {
  id: string;
  title: string;
  description: string;
  giver: string; // entity id
  target_entity: string;
  prerequisites: string[]; // quest ids
}

export interface DialogueNode {
  id: string;
  speaker: string;
  text: string;
  choices: { text: string; next: string | null }[]; // next null ends the conversation
}

export interface Dialogue {
  id: string;
  entity_id: string;
  start_node: string;
  nodes: DialogueNode[];
}

export interface Manifest {
  schema_version: number;
  project_id: string;
  world_version: number;
  zones: Zone[];
  instances: Instance[];
  mechanics?: Mechanic[]; // missing in manifests compiled before mechanics existed
  quests?: Quest[];
  dialogues?: Dialogue[];
  quest_problems?: string[]; // from the generation job's quest check: why a quest can't be finished
  translation_problems?: string[]; // units the translation stage left on the fixed layout, and why
  game?: Game | null; // the generated game GameFrame plays
}

/** A generated game: one module run by runtime.ts (see services/agent/src/laken_agent/game.py). */
export interface Game {
  contract?: number; // the runtime.ts contract the code was written for; older code isn't run
  code: string | null;
  controls: string;
  failed?: Record<string, string>;
  problem?: string | null; // why the last attempt failed
}

/** Load the manifest named in the page URL: /play/?project=<id>&job=<id>. */
export async function loadManifest(search = location.search): Promise<Manifest> {
  const params = new URLSearchParams(search);
  const project = params.get("project");
  const job = params.get("job");
  if (!project || !job) throw new Error("Open the viewer from the Play link in the chat page.");
  const res = await fetch(`/projects/${encodeURIComponent(project)}/jobs/${encodeURIComponent(job)}/manifest`);
  if (!res.ok) throw new Error(`Could not load the manifest (${res.status}): ${await res.text()}`);
  return res.json();
}
