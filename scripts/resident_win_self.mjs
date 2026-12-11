// Positive-only native check of the one approved, reviewed revision.
import assert from 'node:assert/strict';
import {execFileSync} from 'node:child_process';
import {readFileSync} from 'node:fs';
import {resolve, sep} from 'node:path';
import {pathToFileURL} from 'node:url';
assert.equal(process.platform, 'win32');
assert.equal(process.arch, 'arm64');
const changed = execFileSync('git', ['diff-tree', '--no-commit-id', '-r', '--name-only', '-z', 'HEAD^', 'HEAD'], {encoding:'utf8'}).split('\0').filter(Boolean).sort();
// This positional selector is valid only for the pinned revision. Keep private names out of public CI.
assert.equal(changed.length, 3);
const config = JSON.parse(readFileSync('tsconfig.json', 'utf8'));
const dest = resolve(config.compilerOptions.outDir);
const file = resolve(dest, changed[1].replace(/\.ts$/, '.js'));
assert.ok(changed[1].endsWith('.ts') && file.startsWith(dest+sep));
const mod = await import(pathToFileURL(file).href);
const functions = Object.keys(mod).sort().map(k=>mod[k]);
assert.equal(functions.length, 2);
assert.ok(functions.every(f=>typeof f==='function'));
const [absent, read] = functions;
assert.equal(absent(process.pid), false);
const a = read(process.pid), b = read(process.pid);
assert.equal(Object.keys(a).length, 2);
assert.deepEqual(a,b);
assert.ok(Object.values(a).some(x=>typeof x==='string' && x.startsWith(process.platform+':')));
