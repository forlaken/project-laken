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
  behavior?: Behavior | null; // npc or creature: run by npcs.ts
  leads_to?: string | null; // a travel point: E there takes the player to this zone
}

/** See Behavior in services/agent/src/laken_agent/world/schema.py. */
export interface Routine {
  activity?: "idle" | "wander" | "patrol" | "follow";
  at?: string | null;
  route?: string[];
}
export interface Behavior extends Routine {
  speed?: number;
  radius?: number;
  schedule?: (Routine & { from_hour: number })[];
  reactions?: (Routine & { requires: string[]; line?: string; hidden?: boolean })[];
  lines?: string[];
}

/** Something the player does or operates (shooting hoops, riding a ski lift); the generated game plays it. */
export interface Mechanic {
  id: string;
  name: string;
  description?: string; // how it plays; missing in manifests made before generated games
}

/** A change the user asked for; the next Generate builds it by its kind (see changes.py). */
export interface ChangeRequest {
  module: string; // a mechanic id, or "game"
  text: string;
  kind?: "tune" | "edit" | "add" | "rebuild" | null;
}

/** One objective, see QuestStep in services/agent/src/laken_agent/world/schema.py. */
export interface QuestStep {
  kind: "talk" | "reach" | "collect" | "use" | "event";
  target?: string | null; // entity id (talk, reach), mechanic id (use) or event name
  items?: string[]; // collect
  text?: string;
}

export interface Quest {
  id: string;
  title: string;
  description: string;
  giver: string; // entity id
  target_entity?: string | null; // quests saved before steps: reach it, then return to the giver
  steps?: QuestStep[];
  prerequisites: string[]; // quest ids
  requires?: string[]; // flags
  sets?: string[]; // flags set on completion
  reward?: string;
  reward_money?: number;
  reward_goods?: string[];
  return_to_giver?: boolean; // default true
}

export interface DialogueChoice {
  text: string;
  next: string | null; // null ends the conversation
  requires?: string[]; // shown only once these flags are set
  sets?: string[];
}

export interface DialogueNode {
  id: string;
  speaker: string;
  text: string;
  choices: DialogueChoice[];
}

export interface Dialogue {
  id: string;
  entity_id: string;
  start_node: string;
  nodes: DialogueNode[];
  start_when?: { requires: string[]; node: string }[];
}

/** Something the player can own; owning one sets the flag owns_<id>. */
export interface Good {
  id: string;
  name: string;
  description?: string;
  kind?: string;
  price: number;
}

export interface Shop {
  id: string;
  name: string;
  keeper: string; // npc entity id
  stock: { good: string; price?: number | null }[];
  buys?: boolean; // default true: buys goods back for half their price
}

export interface Economy {
  currency: string;
  start_money: number;
}

/** Where a save left the player. */
export interface Whereabouts {
  map?: string;
  at?: Point;
}

/** The map the viewer plays: the one asked for, else the saved one, else the hero's, else the first. The player
 * starts where the save left them on that map, else at the hero's spot on the hero's own map, else at its spawn. */
export function mapOf(manifest: Manifest, id?: string | null, saved?: Whereabouts | null): { zone: Zone; start: Point } {
  const hero = manifest.instances.find((i) => i.type === "hero");
  const find = (z?: string | null) => manifest.zones.find((zone) => zone.id === z);
  const zone = find(id) ?? find(saved?.map) ?? find(hero?.zone_id) ?? manifest.zones[0];
  const start = saved?.at && saved.map === zone.id ? saved.at : hero && hero.zone_id === zone.id ? hero.position : zone.spawn;
  return { zone, start };
}

const ARRIVE_M = 4; // in front of the way back, towards the map's middle

/** Where travelling from map `from` puts the player on map `to`: by the travel point that leads back, else where
 * the map starts. */
export function arrival(manifest: Manifest, to: string, from: string): Point {
  const back = manifest.instances.find((i) => i.zone_id === to && i.leads_to === from);
  if (!back) return mapOf(manifest, to).start;
  const [x, , z] = back.position;
  const d = Math.hypot(x, z);
  return d > ARRIVE_M ? [x - (x / d) * ARRIVE_M, 0, z - (z / d) * ARRIVE_M] : [x, 0, z + ARRIVE_M];
}


export interface Manifest {
  schema_version: number;
  project_id: string;
  world_version: number;
  zones: Zone[];
  instances: Instance[];
  mechanics?: Mechanic[]; // missing in manifests compiled before mechanics existed
  requests?: ChangeRequest[];
  quests?: Quest[];
  dialogues?: Dialogue[];
  goods?: Good[];
  shops?: Shop[];
  economy?: Economy | null;
  quest_problems?: string[]; // from the generation job's quest check: why a quest can't be finished
  translation_problems?: string[]; // units the translation stage left on the fixed layout, and why
  game?: Game | null; // the generated game GameFrame plays
}

/** A generated game: modules run by runtime.ts (see services/agent/src/laken_agent/game.py). */
export interface Game {
  contract?: number; // the runtime.ts contract the code was written for; older games aren't run
  version?: number;
  modules?: { name: string; summary?: string; code: string; params?: { name: string; value: number }[] }[];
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

/** The Art phase's textured view (?view=textured): the style guide and each approved model's GLB; null otherwise. */
export async function loadArt(
  search = location.search,
): Promise<{ guide: { palette: string[]; shader: string } | null; models: Record<string, ArrayBuffer>; variants?: Record<string, number> } | null> {
  const params = new URLSearchParams(search);
  const project = params.get("project");
  if (params.get("view") !== "textured" || !project) return null;
  const res = await fetch(`/projects/${encodeURIComponent(project)}/art/play`);
  if (!res.ok) throw new Error(`Could not load the art (${res.status}): ${await res.text()}`);
  const art: { guide: { palette: string[]; shader: string } | null; models: Record<string, string>; variants?: Record<string, number> } =
    await res.json();
  const models = await Promise.all(
    Object.entries(art.models).map(async ([id, url]) => {
      const r = await fetch(url);
      return [id, r.ok ? await r.arrayBuffer() : null] as const;
    }),
  );
  const loaded = Object.fromEntries(models.filter(([, b]) => b)) as Record<string, ArrayBuffer>;
  return { guide: art.guide, models: loaded, variants: art.variants };
}
