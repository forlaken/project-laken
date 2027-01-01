/**
 * The page a generated game runs in, with runtime.js (src/runtime.ts) inlined: GameFrame shows it in a
 * sandboxed frame, playtest.mjs in headless Chrome. Inlining means the frame loads nothing over the network:
 * a sandboxed frame has no origin, so it couldn't fetch the viewer's files through a login-protected host.
 * The policy also stops the game itself from contacting any server.
 */
const POLICY = [
  "default-src 'none'",
  "script-src 'unsafe-inline' 'unsafe-eval' blob:", // the game module is imported from a blob; Rapier compiles wasm
  "style-src 'unsafe-inline'",
  "img-src data: blob:",
  "connect-src data: blob:", // GLTFLoader fetches a model's embedded textures from blob URLs
  "media-src data: blob:",
  "font-src data:",
].join("; ");

const STYLE = `
  html, body { margin: 0; height: 100%; overflow: hidden; background: #000; font-family: system-ui, sans-serif; }
  #game { width: 100%; height: 100%; display: block; outline: none; }
  #hud { position: fixed; inset: 0; pointer-events: none; color: #fff; }
  #hud * { pointer-events: auto; }
  #tags { position: fixed; inset: 0; pointer-events: none; overflow: hidden; }
  .tag { position: absolute; left: 0; top: 0; padding: 1px 6px; border-radius: 4px; background: #000a; color: #fff;
         font-size: 12px; white-space: nowrap; }
  .tag.area { background: #1e40afbf; font-size: 15px; font-weight: 600; }
  #crash { position: fixed; bottom: 0; left: 0; right: 0; margin: 0; padding: 8px 12px; background: #7f1d1dcc;
           color: #fff; font-size: 12px; white-space: pre-wrap; }`;

export function runtimePage(js: string): string {
  return `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta http-equiv="Content-Security-Policy" content="${POLICY}" />
<style>${STYLE}</style>
</head>
<body>
<canvas id="game" tabindex="0"></canvas>
<div id="tags"></div>
<div id="hud"></div>
<script>${js.replaceAll("</script", "<\/script")}</script>
</body>
</html>`;
}
