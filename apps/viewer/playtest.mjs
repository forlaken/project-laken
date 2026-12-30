// Generation worker entry for play-testing a generated game (see src/runtime.ts and game.py):
// `node playtest.mjs < {"code", "manifest", "scenarios"}` prints {"problems": [...], "scenarios": [...]}, where
// each scenario has its name, expect, the game's state() afterwards, errors and a base64 JPEG screenshot.
// Needs the built viewer (`npm run build`) and Chrome: LAKEN_CHROME, or Playwright's own Chromium.
import { readFile } from "node:fs/promises";
import { createServer } from "node:http";
import { extname, join, resolve, sep } from "node:path";
import { fileURLToPath } from "node:url";
import { chromium } from "playwright-core";

const ROOT = fileURLToPath(new URL("../../services/agent/src/laken_agent/static/play/", import.meta.url));
const TYPES = { ".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".wasm": "application/wasm" };
const START_MS = 15000; // for start() to finish
const IDLE = { name: "idle", steps: [{ keys: [], seconds: 3 }], expect: "the game shows the world and the player" };

let input = "";
for await (const chunk of process.stdin) input += chunk;
const { code, manifest, scenarios } = JSON.parse(input);

const server = createServer(async (req, res) => {
  const path = resolve(join(ROOT, decodeURIComponent(new URL(req.url, "http://x").pathname).replace(/^\/play\//, "")));
  try {
    if (!path.startsWith(resolve(ROOT) + sep)) throw new Error("outside the viewer");
    const body = await readFile(path);
    res.writeHead(200, { "content-type": TYPES[extname(path)] ?? "application/octet-stream" });
    res.end(body);
  } catch {
    res.writeHead(404);
    res.end();
  }
});
await new Promise((ok) => server.listen(0, "127.0.0.1", ok));
const origin = `http://127.0.0.1:${server.address().port}/`;
const url = `${origin}play/runtime.html`;
const browser = await chromium.launch({
  executablePath: process.env.LAKEN_CHROME || undefined,
  args: ["--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist"],
});

const problems = [];
const results = [];
for (const scenario of [IDLE, ...(scenarios ?? []).slice(0, 6)]) {
  const page = await browser.newPage({ viewport: { width: 640, height: 360 } });
  const errors = [];
  page.on("pageerror", (e) => errors.push(String(e.stack || e)));
  // block everything but the viewer's own files, so a draft can't reach other services from the worker
  await page.route("**/*", (route) => (route.request().url().startsWith(origin) ? route.continue() : route.abort()));
  await page.goto(url);
  await page.waitForFunction(() => window.laken);
  // not awaited: a start() that never finishes is caught by the wait below
  await page.evaluate(([m, c]) => void window.laken.run(m, c), [manifest, code]);
  const started = await page
    .waitForFunction(() => window.laken.status().started || window.laken.status().errors.length, null, { timeout: START_MS })
    .then(() => page.evaluate(() => window.laken.status().started))
    .catch(() => false);
  if (!started) {
    const status = await page.evaluate(() => window.laken.status());
    problems.push(`${scenario.name}: start() didn't finish: ${status.errors[0] ?? `still running after ${START_MS / 1000}s`}`);
    await page.close();
    break; // every scenario starts the same way
  }
  const before = await page.evaluate(() => window.laken.status().frames);
  let seconds = 0;
  for (const step of scenario.steps ?? []) {
    const keys = step.keys ?? [];
    for (const key of keys) await page.keyboard.down(key).catch((e) => problems.push(`${scenario.name}: ${e.message}`));
    if (step.click) await page.mouse.click(320, 180);
    const wait = Math.min(Math.max(step.seconds ?? 1, 0.1), 10);
    await page.waitForTimeout(wait * 1000);
    seconds += wait;
    for (const key of keys) await page.keyboard.up(key).catch(() => {});
  }
  const status = await page.evaluate(() => window.laken.status());
  const fps = (status.frames - before) / Math.max(seconds, 0.1);
  const errs = [...new Set([...status.errors, ...errors])].slice(0, 3);
  for (const e of errs) problems.push(`${scenario.name}: ${e.split("\n").slice(0, 3).join(" | ")}`);
  if (fps < 5) problems.push(`${scenario.name}: the game froze (${fps.toFixed(1)} frames per second)`);
  const screenshot = (await page.screenshot({ type: "jpeg", quality: 60 })).toString("base64");
  results.push({ name: scenario.name, expect: scenario.expect, state: status.state, errors: errs, screenshot });
  await page.close();
}
await browser.close();
server.close();
process.stdout.write(JSON.stringify({ problems, scenarios: results }));
