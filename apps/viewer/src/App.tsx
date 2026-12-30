import { useEffect, useState } from "react";
import { GameFrame } from "./GameFrame";
import { loadManifest, type Manifest } from "./manifest";

/** Loads the manifest named in the URL and plays it: the world as wireframes plus its generated game. */
export function App() {
  const [manifest, setManifest] = useState<Manifest | null>(null);
  const [error, setError] = useState<string>();
  useEffect(() => {
    loadManifest().then(setManifest, (e) => setError(String(e.message ?? e)));
  }, []);
  if (error) return <div className="msg">{error}</div>;
  if (!manifest) return <div className="msg">Loading…</div>;
  return <GameFrame manifest={manifest} />;
}
