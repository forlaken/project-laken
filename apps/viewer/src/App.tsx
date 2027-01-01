import { useEffect, useState } from "react";
import { GameFrame } from "./GameFrame";
import type { Art } from "./art";
import { loadArt, loadManifest, type Manifest } from "./manifest";

/** Loads the manifest named in the URL and plays it: the world as wireframes (or textured, with ?view=textured) plus its generated game. */
export function App() {
  const [manifest, setManifest] = useState<Manifest | null>(null);
  const [art, setArt] = useState<Art | null>(null);
  const [error, setError] = useState<string>();
  useEffect(() => {
    Promise.all([loadManifest(), loadArt()]).then(
      ([m, a]) => (setArt(a), setManifest(m)),
      (e) => setError(String(e.message ?? e)),
    );
  }, []);
  if (error) return <div className="msg">{error}</div>;
  if (!manifest) return <div className="msg">Loading…</div>;
  return <GameFrame manifest={manifest} art={art} />;
}
