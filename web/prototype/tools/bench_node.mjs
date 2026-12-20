// node tools/bench_node.mjs kdv '{"adamSteps":2000,"lbfgsIters":300}'
import { readFileSync } from 'node:fs';
import { runToEnd } from '../src/pipeline.js';
const name = process.argv[2] || 'kdv';
const opts = JSON.parse(process.argv[3] || '{}');
const data = JSON.parse(readFileSync(new URL(`../data/${name}.json`, import.meta.url)));
const r = runToEnd(data, opts);
const fmt = (o) => Object.fromEntries(Object.entries(o).map(([k, v]) => [k, +v.toPrecision(3)]));
const fmtT = (r) => Object.fromEntries(Object.entries(r).map(([k, v]) => [k, typeof v === 'number' ? +v.toPrecision(3) : k === 'coefficients' ? fmt(v) : v]));
console.log(JSON.stringify({ name, opts, nTrain: r.nTrain, valLoss: +r.valLoss.toPrecision(3), trace: r.trace.map(fmtT), errs: fmt(r.errs), timing: fmt(r.timing), coef: fmt(r.discovery.coefficients) }));
