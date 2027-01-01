// Generation worker entry for play-testing a generated game (see src/runtime.ts and game.py):
// `node --experimental-strip-types playtest.mjs < {"game": {"modules"}, "manifest", "scenarios"}` prints
// {"problems": [...], "scenarios": [...], "exposes": {...}}, where each scenario has its name, expect, the game's
// state() afterwards, errors and a base64 JPEG screenshot, and exposes is what each module put on `game`.
// Needs the built viewer (`npm run build`, for runtime.js) and Chrome: LAKEN_CHROME, or Playwright's Chromium.
import { readFile } from "node:fs/promises";
import { chromium } from "playwright-core";
import { runtimePage } from "./src/runtimePage.ts";

const RUNTIME = new URL("../../services/agent/src/laken_agent/static/play/runtime.js", import.meta.url);
const START_MS = 15000; // for start() to finish
const IDLE = { name: "idle", steps: [{ keys: [], seconds: 3 }], expect: "the game shows the world and the player", still: true };
const MOVED_M = 1; // further than this with no key pressed: the game moves the player by itself
const START_M = 3; // further than this from the map's start point when play begins: the game moved the player on load
const SAMPLE_MS = 250;

let input = "";
for await (const chunk of process.stdin) input += chunk;
const { game, manifest, scenarios } = JSON.parse(input);
const html = runtimePage(await readFile(RUNTIME, "utf8"));
// every other map loads too, with the player standing still in it
const hero = manifest.instances?.find((i) => i.type === "hero");
const home = hero?.zone_id ?? manifest.zones?.[0]?.id;
const MAPS = (manifest.zones ?? [])
  .filter((z) => z.id !== home)
  .slice(0, 4)
  .map((z) => ({ ...IDLE, name: `map ${z.name}`, map: z.id, expect: `the ${z.name} map shows with the player in it` }));
const startOf = (map) => {
  const zone = manifest.zones?.find((z) => z.id === (map ?? home));
  return zone && (hero && hero.zone_id === zone.id ? hero.position : zone.spawn);
};
const browser = await chromium.launch({
  executablePath: process.env.LAKEN_CHROME || undefined,
  chromiumSandbox: true, // drafts are untrusted until reviewed
  args: ["--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist"],
});

const problems = [];
let exposes = {};
const results = [];
for (const scenario of [IDLE, ...MAPS, ...(scenarios ?? []).slice(0, 8)]) {
  const page = await browser.newPage({ viewport: { width: 640, height: 360 } });
  const errors = [];
  page.on("pageerror", (e) => errors.push(String(e.stack || e)));
  await page.route("**/*", (route) => route.abort()); // a draft may not reach any service from the worker
  await page.setContent(html);
  await page.waitForFunction(() => window.laken);
  // not awaited: a start() that never finishes is caught by the wait below
  await page.evaluate(([m, g, map]) => void window.laken.run(m, g, null, null, map), [manifest, game, scenario.map ?? null]);
  const started = await page
    .waitForFunction(() => window.laken.status().started || window.laken.status().errors.length, null, { timeout: START_MS })
    .then(() => page.evaluate(() => window.laken.status().started))
    .catch(() => false);
  if (!started) {
    const status = await page.evaluate(() => window.laken.status());
    exposes = status.exposes ?? exposes;
    problems.push(`${scenario.name}: start() didn't finish: ${status.errors[0] ?? `still running after ${START_MS / 1000}s`}`);
    await page.close();
    break; // every scenario starts the same way
  }
  const { frames: before, state: first } = await page.evaluate(() => window.laken.status());
  let seconds = 0;
  const track = [];
  for (const step of scenario.steps ?? []) {
    const keys = step.keys ?? [];
    for (const key of keys) await page.keyboard.down(key).catch((e) => problems.push(`${scenario.name}: ${e.message}`));
    if (step.click) await page.mouse.click(320, 180);
    const wait = Math.min(Math.max(step.seconds ?? 1, 0.1), 10);
    if (!scenario.still) await page.waitForTimeout(wait * 1000);
    for (const end = Date.now() + wait * 1000; scenario.still && Date.now() < end; ) {
      await page.waitForTimeout(Math.max(0, Math.min(SAMPLE_MS, end - Date.now())));
      track.push(await page.evaluate(() => window.laken.status().state?.player));
    }
    seconds += wait;
    for (const key of keys) await page.keyboard.up(key).catch(() => {});
  }
  const status = await page.evaluate(() => window.laken.status());
  exposes = status.exposes ?? exposes;
  const fps = (status.frames - before) / Math.max(seconds, 0.1);
  const errs = [...new Set([...status.errors, ...errors])].slice(0, 3);
  for (const e of errs) problems.push(`${scenario.name}: ${e.split("\n").slice(0, 3).join(" | ")}`);
  const from = first?.player;
  const start = startOf(scenario.map);
  if (scenario.still && from) {
    const away = start ? Math.hypot(from[0] - start[0], from[2] - start[2]) : 0;
    if (away > START_M) problems.push(`${scenario.name}: the player started ${away.toFixed(1)} m from the map's start point`);
    const seen = [...track, status.state?.player].filter(Boolean);
    const moved = Math.max(0, ...seen.map((p) => Math.hypot(p[0] - from[0], p[2] - from[2])));
    const fell = Math.max(0, ...seen.map((p) => from[1] - p[1]));
    if (moved > MOVED_M) problems.push(`${scenario.name}: the player moved ${moved.toFixed(1)} m by itself with no key pressed`);
    if (fell > 2) problems.push(`${scenario.name}: the player fell ${fell.toFixed(1)} m by itself`);
  }
  if (fps < 5) problems.push(`${scenario.name}: the game froze (${fps.toFixed(1)} frames per second)`);
  const screenshot = (await page.screenshot({ type: "jpeg", quality: 60 })).toString("base64");
  results.push({ name: scenario.name, expect: scenario.expect, steps: scenario.steps, state: status.state, errors: errs, screenshot });
  await page.close();
}
await browser.close();
process.stdout.write(JSON.stringify({ problems, scenarios: results, exposes }));
