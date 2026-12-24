// Enforces frontend module boundaries (mirrors backend/tests/test_architecture.py).
// Run: npm run check:modules
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join, relative, resolve, dirname, sep } from 'node:path';

const APP = resolve('src/app');
// module -> modules it may import. `core`, `shared` are always allowed; `layout` may use any module.
const ALLOWED = {
  llm: [], mail: [], approvals: [], channels: [], voice: [], connectors: [],
  assistant: ['llm'],
  chat: ['llm', 'approvals', 'voice'],
};

const walk = (d) => readdirSync(d).flatMap((f) => {
  const p = join(d, f);
  return statSync(p).isDirectory() ? walk(p) : p.endsWith('.ts') ? [p] : [];
});
const ownerOf = (file) => {
  const parts = relative(APP, file).split(sep);
  return parts[0] === 'modules' ? parts[1] : parts[0];
};

const errors = [];
const declared = new Set(readdirSync(join(APP, 'modules')));
for (const m of declared) if (!(m in ALLOWED)) errors.push(`modules/${m} is not declared in scripts/check-modules.mjs`);

for (const file of walk(APP)) {
  const owner = ownerOf(file);
  const src = readFileSync(file, 'utf8');
  for (const m of src.matchAll(/(?:from|import)\s*\(?\s*['"](\.[^'"]+)['"]/g)) {
    const target = relative(APP, resolve(dirname(file), m[1])).split(sep);
    const dep = target[0] === 'modules' ? target[1] : target[0];
    if (dep === owner || dep === 'core' || dep === 'shared') continue;
    const where = relative(APP, file);
    if (owner === 'core' || owner === 'shared') errors.push(`${where}: ${owner} must not import ${dep}`);
    else if (owner === 'layout' || where === 'app.routes.ts' || where === 'app.config.ts' || where === 'app.ts') continue;
    else if (!(ALLOWED[owner] ?? []).includes(dep)) errors.push(`${where}: module ${owner} may not import ${dep}`);
  }
}
if (errors.length) { console.error(errors.join('\n')); process.exit(1); }
console.log(`module boundaries ok (${[...declared].sort().join(', ')})`);
