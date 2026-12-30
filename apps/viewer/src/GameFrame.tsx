import { useEffect, useRef } from "react";
import type { Manifest } from "./manifest";

/**
 * Plays a generated game (manifest.game, see services/agent/src/laken_agent/game.py). It runs in a sandboxed
 * frame (runtime.html) without network access, cookies or this page's data; this page only hands it the
 * manifest and code once the frame says it's ready.
 */
export function GameFrame({ manifest }: { manifest: Manifest }) {
  const frame = useRef<HTMLIFrameElement>(null);
  const game = manifest.game!;
  useEffect(() => {
    const onMessage = (e: MessageEvent) => {
      if (e.source !== frame.current?.contentWindow || e.data?.type !== "laken:ready") return;
      frame.current.contentWindow!.postMessage({ type: "laken:run", manifest, code: game.code }, "*");
      frame.current.focus();
    };
    addEventListener("message", onMessage);
    return () => removeEventListener("message", onMessage);
  }, [manifest, game]);
  const classic = `?${new URLSearchParams({ ...Object.fromEntries(new URLSearchParams(location.search)), classic: "1" })}`;
  return (
    <>
      <iframe ref={frame} className="game" src="/play/runtime.html" sandbox="allow-scripts allow-pointer-lock" title="Game" />
      <div className="hud game-hud">
        {game.controls} · <a href={classic}>classic viewer</a>
        {Object.entries(game.failed ?? {}).map(([request, why]) => (
          <div key={request} className="note">
            Couldn't build "{request}": {why}
          </div>
        ))}
      </div>
    </>
  );
}
