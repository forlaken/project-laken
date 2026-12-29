// Generation worker entry for the mechanic tuning stage (Node 22.6+):
// `node --experimental-strip-types tune.mjs < world_manifest.json`
// prints the manifest's mechanics, tuned on its terrain, as JSON. See src/tune.ts.
import { tuneMechanics } from "./src/tune.ts";

let input = "";
for await (const chunk of process.stdin) input += chunk;
process.stdout.write(JSON.stringify(tuneMechanics(JSON.parse(input))));
