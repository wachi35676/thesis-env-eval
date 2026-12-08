// Offline run of the UFA9 evaluator (eval9_core.js) over recorded streams, to prove it equals the frozen Python gates.
// usage: node offline_eq9.mjs CAUSES_JSON OUT_JSON STREAM.jsonl.gz [...]
// CAUSES_JSON: [[id, gateSpec], ...]. Output: {stream: {id: [steps]}}.
// A new life (a new game in the patched build) starts at every record carrying a round_start event: that record is the
// life's reset observation and is not itself evaluated, exactly as no frozen gate passes on a restart step.
import fs from 'node:fs';
import zlib from 'node:zlib';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const core = fs.readFileSync(path.join(here, 'eval9_core.js'), 'utf8');
const E9 = new Function(core + '\nreturn { __ufa9New, __ufa9Start, __ufa9Step };')();

const [causesFile, outFile, ...streams] = process.argv.slice(2);
const causes = JSON.parse(fs.readFileSync(causesFile, 'utf8'));
const out = {};
for (const f of streams) {
  const lines = zlib.gunzipSync(fs.readFileSync(f)).toString('utf8').split('\n').filter((x) => x.trim());
  const recs = lines.map((x) => JSON.parse(x)).filter((r) => r && r.obs);
  const res = {};
  for (const [id] of causes) res[id] = [];
  const st = E9.__ufa9New(causes);
  for (let n = 0; n < recs.length; n++) {
    const r = recs[n], t = (typeof r.i === 'number') ? r.i : n;
    const evs = Array.isArray(r.obs.events) ? r.obs.events : [];
    const restart = evs.some((e) => e && e.type === 'round_start');
    if (n === 0 || restart) { E9.__ufa9Start(st, r.obs); continue; }
    for (const id of E9.__ufa9Step(st, r.obs, evs)) res[id].push(t);
  }
  out[f.replace(/\\/g, '/')] = res;
}
fs.writeFileSync(outFile, JSON.stringify(out));
console.log('streams', streams.length);
