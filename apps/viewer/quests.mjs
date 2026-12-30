// Generation worker entry for the quest check (Node 22.6+):
// `node --experimental-strip-types quests.mjs < world_manifest.json`
// prints the problems that keep quests from being played to the end, as a JSON list. See checkQuests in src/quests.ts.
import { checkQuests } from "./src/quests.ts";

let input = "";
for await (const chunk of process.stdin) input += chunk;
process.stdout.write(JSON.stringify(checkQuests(JSON.parse(input))));
