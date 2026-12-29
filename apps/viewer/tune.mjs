// Generation worker entry for the mechanic tuning stage: `node tune.mjs < world_manifest.json`
// prints the manifest's mechanics, tuned on its terrain, as JSON. See src/tune.ts.
import { tuneMechanics } from "./src/tune.ts";

let input = "";
for await (const chunk of process.stdin) input += chunk;
process.stdout.write(JSON.stringify(tuneMechanics(JSON.parse(input))));
