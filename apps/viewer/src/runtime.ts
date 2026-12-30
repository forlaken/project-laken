/**
 * Runs a Gemini-written game module (see services/agent/src/laken_agent/game.py), bundled as runtime.js and
 * inlined into src/runtimePage.ts. GameFrame shows that page in a sandboxed iframe and posts {manifest, code};
 * the headless play test (playtest.mjs) calls `window.laken.run` itself and reads `window.laken.status()`.
 *
 * The module's default export is `start({THREE, RAPIER, canvas, hud, manifest})`. It owns everything on
 * screen and may return `{state()}`, a JSON summary of the game (player position, score...) for the tests.
 */
import RAPIER from "@dimforge/rapier3d-compat";
import * as THREE from "three";

export interface GameStatus {
  started: boolean;
  frames: number;
  errors: string[];
  state: unknown;
}

const status: GameStatus = { started: false, frames: 0, errors: [], state: null };
let game: { state?: () => unknown } | undefined;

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
const tick = () => {
  status.frames++;
  requestAnimationFrame(tick);
};
requestAnimationFrame(tick);

async function run(manifest: unknown, code: string) {
  try {
    await RAPIER.init();
    const url = URL.createObjectURL(new Blob([code], { type: "text/javascript" }));
    const module = await import(/* @vite-ignore */ url);
    const canvas = document.getElementById("game")!;
    const hud = document.getElementById("hud")!;
    game = await module.default({ THREE, RAPIER, canvas, hud, manifest });
    status.started = true;
    canvas.focus();
  } catch (e) {
    fail(e);
  }
}

function snapshot(): GameStatus {
  try {
    status.state = game?.state?.() ?? null;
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
    run(e.data.manifest, e.data.code);
});
parent.postMessage({ type: "laken:ready" }, "*");
