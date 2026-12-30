// Generation worker entry for trying generated mechanic code (Node 22.6+):
// `node --experimental-strip-types trial.mjs < {"code", "manifest", "checks"}`
// prints a JSON list of problems (empty when the code passes). See src/trial.ts.
import { trial } from "./src/trial.ts";

let input = "";
for await (const chunk of process.stdin) input += chunk;
const { code, manifest, checks } = JSON.parse(input);
process.stdout.write(JSON.stringify(await trial(code, manifest, checks)));
