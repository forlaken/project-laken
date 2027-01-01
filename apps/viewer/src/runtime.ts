/**
 * The game viewer's fixed shell, bundled as runtime.js and inlined into src/runtimePage.ts. GameFrame shows
 * that page in a sandboxed iframe and posts {manifest, game}; the headless play test (playtest.mjs) calls
 * `window.laken.run` itself and reads `window.laken.status()`.
 *
 * Fixed code draws exactly what the world data holds, as wireframes: the zone's terrain (terrain.ts, the same
 * ground as the map and tests) and every entity as a placeholder sized by type, with its name. The game
 * module, written by Gemini (services/agent/src/laken_agent/game.py), or walking.ts until one exists, adds the
 * behaviour: player, camera, controls, physics and mechanics; talking and quests are the fixed story system (story.ts). It never draws the world itself,
 * and whatever it adds is turned into wireframe too, so a real model can later replace each entity's placeholder.
 */
import RAPIER from "@dimforge/rapier3d-compat";
import * as THREE from "three";
import { type Shape, shapeFor } from "./look.ts";
import { dress, type Art } from "./art.ts";
import { Prompts } from "./prompts.ts";
import { type Instance, type Manifest, mapOf, type Whereabouts } from "./manifest.ts";
import { groundsOf, surfaceAt, terrainGeometry } from "./terrain.ts";
import { walking } from "./walking.ts";
import type { Progress } from "./quests";
import { START_HOUR, startNpcs } from "./npcs";
import { type Solid, findPath, floorAt, navGrid, pushOut, sight, solidsOf } from "./collision.ts";
import { AREA, NEAR, type Story, startStory } from "./story";

/** An entity from the world data and the wireframe placeholder standing for it (hidden for the hero). */
export interface Entity {
  instance: Instance;
  object: THREE.Object3D;
  height: number;
  width: number;
}

/** One generated module (see services/agent/src/laken_agent/game.py): its code and adjustable params. */
export interface ModuleSpec {
  name: string;
  code: string;
  params?: { name: string; value: number }[];
}

/** Keyboard and mouse, read by modules each frame. */
export interface Input {
  down(code: string): boolean; // held now
  pressed(code: string): boolean; // went down this frame
  mouse(): { dx: number; dy: number }; // moved this frame while the pointer is locked
}

/** The only HUD: plain text and boxes. Each module gets its own: its prompt line and panel ids are its own. */
export interface Ui {
  prompt(text: string | null): void;
  panel(id: string, html: string | null): void;
  toast(text: string): void;
}

/** What every module's `setup(game, params)` gets, shared by all of them. */
export interface Shared {
  THREE: typeof THREE;
  RAPIER: typeof RAPIER;
  scene: THREE.Scene;
  camera: THREE.PerspectiveCamera;
  manifest: Manifest;
  zone: Manifest["zones"][number];
  heightAt: (x: number, z: number) => number;
  entities: Record<string, Entity>;
  spawn: THREE.Vector3; // where the player starts, on the ground
  input: Input;
  ui: Ui;
  readonly hour: number; // the game clock, 0-24: what routines and shop hours follow, shown on the HUD
  mode: string; // what controls the player: "walking", or the id of the mechanic in use
  player?: { object: THREE.Object3D; velocity: THREE.Vector3; onGround: boolean; yaw: number }; // set by core
  story?: Story; // fixed: emit(event) completes quest steps waiting for that event; flags lists the world's flags
  solids: Solid[]; // buildings, props and characters (and the player, once core set it), see collision.ts
  collide(p: THREE.Vector3, radius: number, skip?: string): boolean; // pushes p out of solids; true if it hit any
  floorAt(x: number, z: number, y: number): number; // the ground, or the top of what feet at y stand on
  sight(from: THREE.Vector3, to: THREE.Vector3): number; // how much of the line is clear of walls and hills, 0..1
  findPath(from: THREE.Vector3, to: THREE.Vector3): THREE.Vector3[]; // waypoints around buildings and water
  [shared: string]: unknown; // whatever a module shares under its name
}

/** What `setup` returns: `update(dt)` runs every frame before drawing; `state()` summarises it for tests. */
export interface Game {
  update?: (dt: number) => void;
  state?: () => unknown;
}

export interface GameStatus {
  started: boolean;
  frames: number;
  errors: string[];
  state: unknown;
  /** What each module put on `game` in its setup, as `key: shape` (see `shape`). */
  exposes: Record<string, Record<string, string>>;
}

const status: GameStatus = { started: false, frames: 0, errors: [], state: null, exposes: {} };

let story: Story | null = null;
let npcs: ReturnType<typeof startNpcs> | null = null;
/** How other modules can use `v`: a function and its arity, a THREE object, or an object's members. */
function shape(v: unknown, depth = 0): string {
  if (typeof v === "function") return `function(${v.length} args)`;
  if (v === null || typeof v !== "object") return typeof v;
  if ((v as { isObject3D?: boolean }).isObject3D) return "THREE.Object3D";
  if ((v as { isVector3?: boolean }).isVector3) return "THREE.Vector3";
  if (Array.isArray(v)) return "array";
  if (depth > 0) return "object";
  const members = Object.entries(Object.getOwnPropertyDescriptors(v)).map(([k, d]) =>
    `${k}: ${d.get ? "getter (read as a value)" : shape(d.value, depth + 1)}`,
  );
  return `{ ${members.join(", ")} }`;
}
const games: [string, Game][] = [];
let sharedState: Shared | undefined;
let shownPrompt: string | null = null;

function fail(error: unknown) {
  const text = String((error as Error)?.stack || error);
  status.errors.push(text);
  let crash = document.getElementById("crash");
  if (!crash) {
    crash = document.body.appendChild(document.createElement("pre"));
    crash.id = "crash";
  }
  crash.textContent = text.split("\n").slice(0, 4).join("\n");
}
addEventListener("error", (e) => fail(e.error ?? e.message));
addEventListener("unhandledrejection", (e) => fail(e.reason));

const wires = new WeakMap<THREE.Material, THREE.Material>();
/** The wireframe version of a material: same colour, no shading or textures. */
function wire(material: THREE.Material): THREE.Material {
  if ((material as THREE.MeshBasicMaterial).wireframe && material.type === "MeshBasicMaterial") return material;
  let w = wires.get(material);
  if (!w) {
    const m = material as THREE.MeshStandardMaterial;
    w = new THREE.MeshBasicMaterial({
      color: m.color ?? 0xffffff,
      vertexColors: m.vertexColors,
      wireframe: true,
      transparent: m.transparent,
      opacity: m.opacity,
    });
    wires.set(material, w);
  }
  return w;
}
function wireframe(root: THREE.Object3D) {
  root.traverse((o) => {
    const mesh = o as THREE.Mesh;
    if (!mesh.isMesh) return;
    mesh.material = Array.isArray(mesh.material) ? mesh.material.map(wire) : wire(mesh.material);
  });
}

/** Builds one map (mapOf: the one asked for, else the saved one, else the hero's) from the world data only. The hero goes
 * wherever the player starts, so its model comes along to other maps. */
function buildWorld(manifest: Manifest, scene: THREE.Scene, labels: HTMLElement, map: string | null, saved: Whereabouts | null) {
  const { zone, start } = mapOf(manifest, map, saved);
  const ground = groundsOf(manifest)[zone.id];
  const height = (x: number, z: number) => surfaceAt(ground, x, z);
  scene.background = new THREE.Color("#0b1020");
  scene.fog = new THREE.Fog("#0b1020", 60, ground.look.fog || zone.terrain.size);
  const land = scene.add(new THREE.Mesh(terrainGeometry(ground), new THREE.MeshBasicMaterial({ vertexColors: true, wireframe: true }))).children.at(-1)!;
  ground.features.forEach((f, i) => {
    if (f.kind !== "lake") return;
    const lake = new THREE.Mesh(new THREE.CircleGeometry(f.width, 48).rotateX(-Math.PI / 2), new THREE.MeshBasicMaterial({ color: ground.look.water }));
    lake.position.set(f.points[0].x, ground.levels[i], f.points[0].z);
    scene.add(lake);
  });
  const entities: Record<string, Entity> = {};
  const tags: Tag[] = [];
  for (const instance of manifest.instances.filter((i) => i.zone_id === zone.id || i.type === "hero")) {
    const [x, , z] = instance.type === "hero" ? start : instance.position;
    const object = new THREE.Group();
    object.name = instance.id;
    object.position.set(x, height(x, z), z);
    object.rotation.y = (instance.rotation_y * Math.PI) / 180;
    let size = { height: 0, width: 0 };
    if (instance.type !== "area") {
      const shape = shapeFor(instance);
      size = shape;
      const r = shape.width / 2;
      if (shape.building) object.add(...buildingMeshes(shape));
      else {
        const geometry =
          shape.kind === "capsule" ? new THREE.CapsuleGeometry(r, shape.height - 2 * r, 4, 8) : new THREE.BoxGeometry(shape.width, shape.height, shape.width);
        const mesh = new THREE.Mesh(geometry, new THREE.MeshBasicMaterial({ color: shape.color }));
        mesh.position.y = shape.height / 2;
        object.add(mesh);
      }
      object.visible = instance.type !== "hero"; // the game's player stands in for the hero
    }
    scene.add(object);
    entities[instance.id] = { instance, object, ...size };
    if (instance.type === "hero") continue;
    const tag = labels.appendChild(document.createElement("div"));
    tag.className = instance.type === "area" ? "tag area" : "tag";
    tag.textContent = instance.name;
    tags.push([object, instance.type === "area" ? 8 : size.height + 0.4, tag, instance.type === "area"]);
  }
  const [sx, , sz] = start;
  const spawn = new THREE.Vector3(sx, height(sx, sz), sz);
  const lakes = ground.features.flatMap((f, i) => (f.kind === "lake" ? [{ f, level: ground.levels[i] }] : []));
  const water = (x: number, z: number) => lakes.some(({ f, level }) => Math.hypot(x - f.points[0].x, z - f.points[0].z) < f.width && height(x, z) < level);
  return { zone, height, entities, spawn, tags, water, land };
}

/** A building's placeholder in its box: walls, a four-sided roof and a door on the front (+Z). */
function buildingMeshes(shape: Shape): THREE.Mesh[] {
  const { width: w, height: h } = shape;
  const wall = h * 0.65;
  const walls = new THREE.Mesh(new THREE.BoxGeometry(w, wall, w), new THREE.MeshBasicMaterial({ color: shape.color }));
  walls.position.y = wall / 2;
  const roof = new THREE.Mesh(new THREE.ConeGeometry(w * Math.SQRT1_2, h - wall, 4).rotateY(Math.PI / 4), new THREE.MeshBasicMaterial({ color: "#7c4a3a" }));
  roof.position.y = wall + (h - wall) / 2;
  const door = new THREE.Mesh(new THREE.BoxGeometry(w * 0.28, wall * 0.6, 0.05), new THREE.MeshBasicMaterial({ color: "#3f2a1d" }));
  door.position.set(0, wall * 0.3, w / 2 + 0.03);
  return [walls, roof, door];
}

/** A name tag: the entity it follows (characters move), its height above it, the tag, and whether it's an area's. */
type Tag = [THREE.Object3D, number, HTMLElement, boolean];

/** Places each name tag over its entity on screen; tags behind the camera, far away or of hidden entities are hidden. */
function placeTags(tags: Tag[], camera: THREE.Camera) {
  const p = new THREE.Vector3();
  for (const [object, above, tag, always] of tags) {
    const at = object.position.clone().setY(object.position.y + above);
    p.copy(at).project(camera);
    const near = always || at.distanceTo(camera.position) < 60;
    tag.style.display = p.z < 1 && near && (always || object.visible) ? "" : "none";
    tag.style.transform = `translate(-50%, -100%) translate(${((p.x + 1) / 2) * innerWidth}px, ${((1 - p.y) / 2) * innerHeight}px)`;
  }
}

/**
 * Pick mode: the entity under the mouse is outlined, and a click tells the studio what was picked (laken:picked): an
 * entity by id, or a spot on the ground with the nearest area. Esc leaves pick mode (laken:picking). Returns a per-frame
 * call that keeps the outline on a moving entity and drops it when pick mode ends.
 */
function pickIn(canvas: HTMLCanvasElement, camera: THREE.Camera, scene: THREE.Scene, world: ReturnType<typeof buildWorld>) {
  const ray = new THREE.Raycaster();
  const pickable = Object.values(world.entities).filter((e) => e.instance.type !== "hero" && e.instance.type !== "area");
  const outline = new THREE.BoxHelper(new THREE.Object3D(), "#facc15");
  outline.visible = false;
  scene.add(outline);
  let hovered: Entity | null = null;
  const aim = (e: MouseEvent) => {
    const r = canvas.getBoundingClientRect();
    ray.setFromCamera(new THREE.Vector2(((e.clientX - r.left) / r.width) * 2 - 1, -((e.clientY - r.top) / r.height) * 2 + 1), camera);
  };
  const entityAt = (): Entity | null => {
    const ground = ray.intersectObject(world.land)[0]?.distance ?? Infinity; // a hill in front hides what is behind it
    for (const hit of ray.intersectObjects(pickable.map((p) => p.object).filter((o) => o.visible), true)) {
      if (hit.distance > ground) break;
      for (let o: THREE.Object3D | null = hit.object; o; o = o.parent) if (world.entities[o.name]?.object === o) return world.entities[o.name];
    }
    return null;
  };
  canvas.addEventListener("pointermove", (e) => {
    if (!picking) return;
    aim(e);
    hovered = entityAt();
    canvas.style.cursor = hovered ? "pointer" : "crosshair";
  });
  canvas.addEventListener("click", (e) => {
    if (!picking) return;
    aim(e);
    const map = world.zone.id;
    const picked = entityAt();
    if (picked) return parent.postMessage({ type: "laken:picked", id: picked.instance.id, map }, "*");
    const ground = ray.intersectObject(world.land)[0]?.point;
    if (!ground) return;
    const areas = Object.values(world.entities).filter((a) => a.instance.type === "area");
    const dist = (a: Entity) => Math.hypot(a.object.position.x - ground.x, a.object.position.z - ground.z);
    const area = areas.sort((a, b) => dist(a) - dist(b))[0];
    parent.postMessage({ type: "laken:picked", id: null, map, at: [Math.round(ground.x), Math.round(ground.z)], area: area?.instance.id ?? null }, "*");
  });
  addEventListener("keydown", (e) => {
    if (!picking || e.code !== "Escape") return;
    picking = false;
    parent.postMessage({ type: "laken:picking", on: false }, "*");
  });
  return () => {
    if (!picking) hovered = null;
    if (!picking && canvas.style.cursor) canvas.style.cursor = "";
    outline.visible = !!hovered;
    if (hovered) outline.setFromObject(hovered.object);
  };
}

function makeInput(canvas: HTMLCanvasElement): Input & { endFrame(): void } {
  const held = new Set<string>(), fresh = new Set<string>();
  let dx = 0, dy = 0;
  addEventListener("keydown", (e) => {
    if (!held.has(e.code)) fresh.add(e.code);
    held.add(e.code);
  });
  addEventListener("keyup", (e) => held.delete(e.code));
  addEventListener("blur", () => held.clear());
  canvas.addEventListener("click", () => picking || canvas.requestPointerLock?.());
  addEventListener("mousemove", (e) => {
    if (document.pointerLockElement !== canvas) return;
    dx += e.movementX;
    dy += e.movementY;
  });
  return {
    down: (code) => held.has(code),
    pressed: (code) => fresh.has(code),
    mouse: () => ({ dx, dy }),
    endFrame() {
      fresh.clear();
      dx = dy = 0;
    },
  };
}

function makeHud(hud: HTMLElement) {
  const box = (css: string) => {
    const d = hud.appendChild(document.createElement("div"));
    d.style.cssText = "position:fixed;font-size:13px;background:#000a;padding:6px 10px;border-radius:6px;" + css;
    d.hidden = true;
    return d;
  };
  const panels = hud.appendChild(document.createElement("div"));
  panels.style.cssText = "position:fixed;top:12px;left:12px;display:flex;flex-direction:column;gap:6px;max-width:40%";
  const prompt = box("bottom:48px;left:50%;transform:translateX(-50%)");
  const toast = box("top:12px;left:50%;transform:translateX(-50%)");
  const open: Record<string, HTMLElement> = {};
  const prompts = new Prompts();
  let toastTimer: ReturnType<typeof setTimeout> | undefined;
  const ui = (module: string): Ui => ({
    prompt: (text) => prompts.set(module, text),
    panel(name, html) {
      const id = `${module}:${name}`;
      if (html == null) {
        open[id]?.remove();
        delete open[id];
        return;
      }
      if (!open[id]) {
        open[id] = panels.appendChild(document.createElement("div"));
        open[id].style.cssText = "font-size:13px;background:#000a;padding:6px 10px;border-radius:6px";
      }
      open[id].innerHTML = html;
    },
    toast(text) {
      toast.textContent = text;
      toast.hidden = false;
      clearTimeout(toastTimer);
      toastTimer = setTimeout(() => (toast.hidden = true), 2500);
    },
  });
  /** Shows the prompt line of whoever is in control (see prompts.ts); returns it. */
  const draw = (mode: string) => {
    const text = prompts.shown(mode === "walking" ? "core" : mode);
    prompt.hidden = !text;
    prompt.textContent = text ?? "";
    return text;
  };
  return { ui, draw };
}

/** Load order: core, then the mechanics. A "dialogue" module from older games is skipped: story.ts does that now. */
function ordered(modules: ModuleSpec[]): ModuleSpec[] {
  return modules.filter((m) => m.name !== "dialogue").sort((a, b) => Number(b.name === "core") - Number(a.name === "core"));
}

let picking = false; // the studio's pick mode: the mouse is free, and clicking the world opens its chat in the studio
let focus: string | null = null; // the entity the studio asked to show: the player is put beside it, once
let focusMap: string | null = null; // its map, travelled to when it isn't on this one

async function run(manifest: Manifest, spec: { modules: ModuleSpec[] } | null, saved: Progress | null = null, art: Art | null = null, map: string | null = null) {
  try {
    await RAPIER.init();
    const canvas = document.getElementById("game") as HTMLCanvasElement;
    const hud = document.getElementById("hud")!;
    const renderer = new THREE.WebGLRenderer({ canvas, antialias: true });
    const camera = new THREE.PerspectiveCamera(60, 1, 0.1, 3000);
    const resize = () => {
      renderer.setSize(innerWidth, innerHeight, false);
      camera.aspect = innerWidth / innerHeight;
      camera.updateProjectionMatrix();
    };
    resize();
    addEventListener("resize", resize);
    const scene = new THREE.Scene();
    const world = buildWorld(manifest, scene, document.getElementById("tags")!, map, saved);
    const animateArt = art ? await dress(scene, world.entities, art, renderer) : null;
    camera.position.copy(world.spawn).add(new THREE.Vector3(0, 3, 6));
    camera.lookAt(world.spawn);
    const input = makeInput(canvas);
    const ui = makeHud(hud);
    const solids = solidsOf(world.entities);
    const nav = navGrid(world.zone.terrain.size, solids, world.water);
    const shared: Shared = {
      THREE, RAPIER, scene, camera, manifest, zone: world.zone, heightAt: world.height, entities: world.entities,
      spawn: world.spawn, input, ui: ui.ui("core"), mode: "walking", solids,
      get hour() {
        return npcs?.hour ?? START_HOUR;
      },
      collide: (p, radius, skip) => pushOut(p, radius, solids, skip),
      floorAt: (x, z, y) => floorAt(x, z, y, solids, world.height),
      sight: (from, to) => sight(from, to, solids, world.height),
      findPath: (from, to) => findPath(nav, from, to).map((p) => new THREE.Vector3(p.x, world.height(p.x, p.z), p.z)),
    };
    story = shared.story = startStory(shared, ui.ui("dialogue"), saved, (progress) => parent.postMessage({ type: "laken:save", progress }, "*"), (to) => parent.postMessage({ type: "laken:travel", map: to }, "*"));
    npcs = startNpcs(shared, ui.ui("npcs"), () => story?.flags ?? [], () => story?.talking ?? null);
    // one game object for all, except that each module's ui is its own
    const view = (name: string) => {
      const own = ui.ui(name);
      return new Proxy(shared, { get: (t, k) => (k === "ui" ? own : Reflect.get(t, k)) });
    };
    const specs = spec?.modules?.length ? ordered(spec.modules) : [{ name: "core", code: "" }];
    for (const m of specs) {
      const setup = m.code
        ? (await import(/* @vite-ignore */ URL.createObjectURL(new Blob([m.code], { type: "text/javascript" })))).default
        : walking;
      const params = Object.fromEntries((m.params ?? []).map((p) => [p.name, p.value]));
      const before = new Set(Object.keys(shared));
      try {
        games.push([m.name, (await setup(view(m.name), params)) ?? {}]);
        const own = Object.keys(shared).filter((k) => !before.has(k));
        const described = (d?: PropertyDescriptor) => (d?.get ? "getter (read as a value)" : shape(d?.value));
        status.exposes[m.name] = Object.fromEntries(
          own.map((k) => [k, described(Object.getOwnPropertyDescriptor(shared, k))]),
        );
      } catch (e) {
        throw new Error(`${m.name}: ${(e as Error)?.stack || e}`);
      }
    }
    const stopPicking = pickIn(canvas, camera, scene, world);
    const you = shared.player?.object;
    if (you) solids.push({ id: "player", at: you.position, hx: 0.35, hz: 0.35, angle: 0, height: 1.8, round: true, moves: true });
    // The hero's model moves to the player in place of its placeholder, unless the player's body is hidden (first
    // person). The hero's own object stays put: NPC routines may use it as a waypoint.
    const heroId = art && you ? Object.keys(art.models).find((id) => world.entities[id]?.instance.type === "hero") : undefined;
    const avatar = heroId && you ? new THREE.Group().add(world.entities[heroId].object.children[0]) : undefined;
    // The player's own body stops being drawn, but its visibility stays the game's: a core may show or hide it
    // every frame (e.g. in first person), and the model follows that.
    const body = you ? [...you.children] : [];
    const wear = () => {
      if (avatar) avatar.visible = body.some((c) => c.visible);
    };
    if (avatar && you) {
      body.forEach((c) => c.traverse((o) => o.layers.disableAll()));
      wear();
      you.add(avatar); // turns about the player's feet, keeping the model's fitted offset
    }
    sharedState = shared;
    status.started = true;
    let last = performance.now();
    renderer.setAnimationLoop((now) => {
      status.frames++;
      const dt = Math.min((now - last) / 1000, 0.05);
      last = now;
      for (const entry of games) {
        try {
          entry[1].update?.(dt);
        } catch (e) {
          fail(`${entry[0]}: ${(e as Error)?.stack || e}`);
          entry[1] = { state: entry[1].state }; // one report, not one per frame
        }
      }
      try {
        npcs?.update(dt);
      } catch (e) {
        fail(`npcs: ${(e as Error)?.stack || e}`);
        npcs = null;
      }
      try {
        story?.update();
      } catch (e) {
        fail(`story: ${(e as Error)?.stack || e}`);
        story = null;
      }
      input.endFrame();
      shownPrompt = ui.draw(shared.mode);
      if (avatar) avatar.rotation.y = (shared.player?.yaw ?? 0) + Math.PI; // the player looks down -Z at yaw 0
      wear();
      if (animateArt) animateArt(dt);
      else wireframe(scene);
      if (focus && !world.entities[focus]) {
        if (focusMap && focusMap !== world.zone.id) parent.postMessage({ type: "laken:travel", map: focusMap }, "*");
        [focus, focusMap] = [null, null]; // travelling: the restarted game is asked again
      }
      if (focus) {
        // Show in game: the player stands beside it, facing it, and plays on from there
        const target = world.entities[focus];
        const at = target.object.getWorldPosition(new THREE.Vector3());
        const pl = shared.player;
        if (pl && you && target.instance.type !== "hero") {
          const solid = solids.find((s) => s.id === focus);
          // just outside the range that reaches or picks it up: showing it mustn't play a quest step
          const reach = Math.max((solid ? Math.max(solid.hx, solid.hz) : 0.5) + 1.5, (target.instance.type === "area" ? AREA : NEAR) + 1);
          const edge = world.zone.terrain.size / 2 - 1; // stay on the map, beside an area at its edge too
          const clamp = (v: number) => Math.min(edge, Math.max(-edge, v));
          // from the player's side, or from the map's middle when that side is off the map and in range
          const spots = [[you.position.x - at.x, you.position.z - at.z], [-at.x, -at.z], [0, 1]].map(([x, z]) => {
            const d = Math.hypot(x, z) || 1;
            return new THREE.Vector3(clamp(at.x + (x / d) * reach), at.y, clamp(at.z + (z / d) * reach));
          });
          you.position.copy(spots.find((v) => Math.hypot(v.x - at.x, v.z - at.z) >= reach - 0.01) ?? spots[0]);
          const away = new THREE.Vector3(you.position.x - at.x, 0, you.position.z - at.z);
          shared.collide(you.position, 0.35, "player");
          you.position.y = shared.floorAt(you.position.x, you.position.z, world.height(you.position.x, you.position.z) + 0.5);
          pl.velocity.set(0, 0, 0);
          pl.yaw = Math.atan2(away.x, away.z); // yaw 0 looks down -Z
        } else if (!pl) {
          camera.position.set(at.x + 7, at.y + 6, at.z + 9);
          camera.lookAt(at.x, at.y + 1, at.z);
        }
        [focus, focusMap] = [null, null];
        parent.postMessage({ type: "laken:shown" }, "*");
        canvas.focus();
      }
      stopPicking();
      placeTags(world.tags, camera);
      renderer.render(scene, camera);
    });
    canvas.focus();
  } catch (e) {
    fail(e);
  }
}

function snapshot(): GameStatus {
  try {
    const p = sharedState?.player?.object.position;
    const modules = Object.fromEntries(games.map(([name, g]) => [name, g.state?.() ?? null]));
    status.state = sharedState
      ? {
          mode: sharedState.mode,
          player: p && [p.x, p.y, p.z].map((v) => Math.round(v * 100) / 100),
          prompt: shownPrompt,
          modules,
          story: story?.state() ?? null,
          npcs: npcs?.state() ?? null,
        }
      : null;
  } catch (e) {
    fail(e);
  }
  return status;
}

Object.assign(window, { laken: { run, status: snapshot } });
// Only the viewer that framed this page, and only inside the sandbox (an opaque "null" origin): opened any
// other way, game code would run with the site's origin and storage.
addEventListener("message", (e) => {
  if (e.source === parent && parent !== window && self.origin === "null" && e.data?.type === "laken:run")
    run(e.data.manifest, e.data.game ?? null, e.data.save ?? null, e.data.art ?? null, e.data.map ?? null);
  if (e.source === parent && parent !== window && self.origin === "null" && e.data?.type === "laken:pick") {
    picking = !!e.data.on;
    if (picking) document.exitPointerLock?.();
  }
  if (e.source === parent && parent !== window && self.origin === "null" && e.data?.type === "laken:focus")
    [focus, focusMap] = typeof e.data.id === "string" ? [e.data.id, typeof e.data.map === "string" ? e.data.map : null] : [null, null];
});
parent.postMessage({ type: "laken:ready" }, "*");
