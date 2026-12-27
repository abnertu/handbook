import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { createHash } from 'node:crypto';
import { once } from 'node:events';
import { cpSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { test } from 'node:test';
import { fileURLToPath, pathToFileURL } from 'node:url';

const CONTENT = '#!/bin/sh\n';
// Many tools in a row, so that two processes meet in the same step of one of them.
const NAMES = Array.from({ length: 100 }, (_, i) => `demo${i}`);

/**
 * Copies tools.mjs to a directory with an empty cache, because the cache path comes from the place
 * of the module. Returns the URL of the copy.
 * @param {import('node:test').TestContext} t
 */
function emptyCache(t) {
	const root = mkdtempSync(join(tmpdir(), 'handbook-tools-'));

	t.after(() => {
		rmSync(root, { recursive: true });
	});

	for (const name of ['files.mjs', 'tools.mjs']) {
		cpSync(fileURLToPath(new URL(name, import.meta.url)), join(root, 'scripts', name));
	}

	const tool = {
		version: '1.0.0',
		url: `data:,${encodeURIComponent(CONTENT)}`,
		sha256: createHash('sha256').update(CONTENT).digest('hex'),
	};

	writeFileSync(
		join(root, 'scripts/tools.json'),
		JSON.stringify(Object.fromEntries(NAMES.map((name) => [name, tool]))),
	);

	return pathToFileURL(join(root, 'scripts/tools.mjs')).href;
}

test('parallel jobs with an empty cache all get the tool', async (t) => {
	/** @type {unknown} */
	const copy = await import(emptyCache(t));
	const { toolPath } = /** @type {typeof import('./tools.mjs')} */ (copy);
	const paths = await Promise.all(NAMES.map(() => toolPath('demo0')));

	for (const path of paths) assert.equal(readFileSync(path, 'utf8'), CONTENT);
});

test('two processes with an empty cache both get each tool', async (t) => {
	const script = `
		import { readFileSync } from 'node:fs';
		const { toolPath } = await import(${JSON.stringify(emptyCache(t))});
		process.stdout.write('ready');
		await new Promise((resolve) => process.stdin.once('data', resolve));
		process.stdin.destroy();
		for (const name of ${JSON.stringify(NAMES)}) {
			if (readFileSync(await toolPath(name), 'utf8') !== ${JSON.stringify(CONTENT)}) throw new Error(name);
		}`;
	const children = [0, 1].map(() =>
		spawn(process.execPath, ['--input-type=module', '--eval', script], {
			stdio: ['pipe', 'pipe', 'inherit'],
		}),
	);
	const exits = children.map((child) => once(child, 'exit'));

	// Both start at the same time, after the slow start of Node.js.
	await Promise.all(children.map((child) => once(child.stdout, 'data')));
	for (const child of children) child.stdin.write('go');

	assert.deepEqual(await Promise.all(exits), [
		[0, null],
		[0, null],
	]);
});
