import { useEffect, useRef, useState } from "react";
import type { Manifest } from "./manifest";
import { runtimePage } from "./runtimePage";

const CONTRACT = 3; // see runtime.ts and CONTRACT in game.py

/**
 * The game viewer: the world as wireframes plus its generated game (manifest.game, see
 * services/agent/src/laken_agent/game.py), or plain walking until one exists. It runs in a sandboxed
 * frame (src/runtimePage.ts) without network access, cookies or this page's data; this page only hands it the
 * manifest and modules once the frame says it's ready.
 */
export function GameFrame({ manifest }: { manifest: Manifest }) {
  const frame = useRef<HTMLIFrameElement>(null);
  const [page, setPage] = useState<string>();
  const [error, setError] = useState<string>();
  const game = manifest.game;
  const modules = game?.contract === CONTRACT && game.modules?.length ? game.modules : null;
  useEffect(() => {
    fetch(`${import.meta.env.BASE_URL}runtime.js`)
      .then((res) => (res.ok ? res.text() : Promise.reject(new Error(`runtime.js: ${res.status}`))))
      .then((js) => setPage(runtimePage(js)))
      .catch((e) => setError(String(e)));
  }, []);
  useEffect(() => {
    const onMessage = (e: MessageEvent) => {
      if (e.source !== frame.current?.contentWindow || e.data?.type !== "laken:ready") return;
      frame.current.contentWindow!.postMessage({ type: "laken:run", manifest, game: modules && { modules } }, "*");
      frame.current.focus();
    };
    addEventListener("message", onMessage);
    return () => removeEventListener("message", onMessage);
  }, [manifest, modules]);
  if (error) return <div className="msg">Couldn't load the game player ({error}).</div>;
  return (
    <>
      {page && <iframe ref={frame} className="game" srcDoc={page} sandbox="allow-scripts allow-pointer-lock" title="Game" />}
      <div className="hud">
        {modules ? `Game v${game?.version ?? 1} · ${game?.controls}` : "No game written yet: Generate writes one."} · click the game to play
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
