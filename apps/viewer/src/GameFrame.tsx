import { useEffect, useRef, useState } from "react";
import type { Art } from "./art";
import { type Manifest, mapOf } from "./manifest";
import { runtimePage } from "./runtimePage";

const CONTRACT = 3; // see runtime.ts and CONTRACT in game.py

/**
 * The game viewer: the world as wireframes plus its generated game (manifest.game, see
 * services/agent/src/laken_agent/game.py), or plain walking until one exists. It runs in a sandboxed
 * frame (src/runtimePage.ts) without network access, cookies or this page's data; this page only hands it the
 * manifest and modules once the frame says it's ready.
 */
/** A storage call, or null where the browser blocks site storage: the game then runs without saving. */
function stored<T>(use: () => T): T | null {
  try {
    return use();
  } catch {
    return null;
  }
}

export function GameFrame({ manifest, art = null }: { manifest: Manifest; art?: Art | null }) {
  const frame = useRef<HTMLIFrameElement>(null);
  const [page, setPage] = useState<string>();
  const [error, setError] = useState<string>();
  const [restarts, setRestarts] = useState(0);
  const picking = useRef(false); // the studio's pick mode, sent again when the game restarts
  const focus = useRef<unknown>(null); // the studio's Show in game request until the game has done it (sent again after travel)
  const [map, setMap] = useState(() => new URLSearchParams(location.search).get("map"));
  const pickMap = (id: string) => {
    const url = new URL(location.href);
    url.searchParams.set("map", id);
    stored(() => history.replaceState(null, "", url));
    setMap(id);
    setRestarts((n) => n + 1);
  };
  const game = manifest.game;
  const modules = game?.contract === CONTRACT && game.modules?.length ? game.modules : null;
  useEffect(() => {
    fetch(`${import.meta.env.BASE_URL}runtime.js`)
      .then((res) => (res.ok ? res.text() : Promise.reject(new Error(`runtime.js: ${res.status}`))))
      .then((js) => setPage(runtimePage(js)))
      .catch((e) => setError(String(e)));
  }, []);
  const saveKey = `laken:story:${manifest.project_id}`;
  useEffect(() => {
    const onMessage = (e: MessageEvent) => {
      // the studio showing an entity in the game: passed on to the sandboxed game
      if (e.source === parent && parent !== window && e.data?.type === "laken:focus") {
        focus.current = e.data.id ? e.data : null;
        frame.current?.contentWindow?.postMessage(e.data, "*");
        frame.current?.focus(); // the keys play the game again, not the studio's button
      }
      if (e.source === parent && parent !== window && e.data?.type === "laken:pick") {
        picking.current = !!e.data.on;
        frame.current?.contentWindow?.postMessage(e.data, "*");
      }
      if (e.source !== frame.current?.contentWindow) return;
      // what the player picked in the game, or pick mode ended there: for the studio
      if (e.data?.type === "laken:picked" || e.data?.type === "laken:picking") {
        if (e.data.type === "laken:picking") picking.current = !!e.data.on;
        if (parent !== window) parent.postMessage(e.data, "*");
      }
      if (e.data?.type === "laken:shown") {
        focus.current = null;
        frame.current?.blur(); // focus again once the player is placed: a first focus can land before the game takes keys
        frame.current?.focus();
      }
      if (e.data?.type === "laken:save") stored(() => localStorage.setItem(saveKey, JSON.stringify(e.data.progress)));
      if (e.data?.type === "laken:travel" && typeof e.data.map === "string") pickMap(e.data.map);
      if (e.data?.type !== "laken:ready") return;
      const save = stored(() => JSON.parse(localStorage.getItem(saveKey) ?? "null"));
      frame.current.contentWindow!.postMessage({ type: "laken:run", manifest, game: modules && { modules }, save, art, map }, "*");
      if (focus.current) frame.current.contentWindow!.postMessage(focus.current, "*");
      if (picking.current) frame.current.contentWindow!.postMessage({ type: "laken:pick", on: true }, "*");
      frame.current.focus();
    };
    addEventListener("message", onMessage);
    return () => removeEventListener("message", onMessage);
  }, [manifest, modules, saveKey, art, map]);
  if (error) return <div className="msg">Couldn't load the game player ({error}).</div>;
  return (
    <>
      {page && <iframe key={restarts} ref={frame} className="game" srcDoc={page} sandbox="allow-scripts allow-pointer-lock" title="Game" />}
      <div className="hud">
        {modules ? `Game v${game?.version ?? 1} · ${game?.controls}` : "No game written yet: Generate writes one."} · click the game to play
        {manifest.zones.length > 1 ? (
          <select value={mapOf(manifest, map, stored(() => JSON.parse(localStorage.getItem(saveKey) ?? "null"))).zone.id} onChange={(e) => {
            focus.current = null; // the player picked a map: stop showing the entity from elsewhere
            pickMap(e.target.value);
          }} title="Map to play">
            {manifest.zones.map((z) => (
              <option key={z.id} value={z.id}>
                {z.name}
              </option>
            ))}
          </select>
        ) : null}
        {manifest.quests?.length ? (
          <button onClick={() => (stored(() => localStorage.removeItem(saveKey)), setRestarts((n) => n + 1))}>Restart quests</button>
        ) : null}
        {game?.problem && <div className="note">The last Generate couldn't write the game: {game.problem}</div>}
        {Object.entries(game?.failed ?? {}).map(([request, why]) => (
          <div key={request} className="note">
            Couldn't build "{request}": {why}
          </div>
        ))}
      </div>
    </>
  );
}
