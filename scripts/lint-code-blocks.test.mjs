// Tests for scripts/lint-code-blocks.mjs. They run the real ShellCheck, hadolint and
// systemd-analyze, so scripts/tools.mjs downloads the pinned tools first.
import assert from 'node:assert/strict';
import { before, test } from 'node:test';
import { lintCodeBlocks } from './lint-code-blocks.mjs';
import { ensureTools } from './tools.mjs';

before(async () => {
	await ensureTools();
});

/**
 * Builds a page from lines.
 * @param {string[]} lines
 */
const page = (lines) => `${lines.join('\n')}\n`;

/**
 * The problems of one page, without the file name.
 * @param {string} text
 */
async function problems(text) {
	const found = await lintCodeBlocks('page.mdx', text);

	return found.map((line) => line.replace(/^page\.mdx:/, ''));
}

test('a ShellCheck problem is reported at its line in the page', async () => {
	const found = await problems(page(['Text.', '', '```sh', 'echo hi', 'echo $1', '```']));

	assert.equal(found.length, 1);
	assert.match(found[0] ?? '', /^5: sh: SC2086 /);
});

test('a variable set in an earlier block is defined in a later block', async () => {
	const text = page([
		'```sh',
		'name=world',
		'```',
		'',
		'Then:',
		'',
		'```sh',
		'echo "hello $name"',
		'```',
	]);

	assert.deepEqual(await problems(text), []);
});

test('a block that starts with #! is checked alone, for the shell that it names', async () => {
	const text = page([
		'```sh',
		'name=world',
		'```',
		'',
		'```sh',
		'#!/bin/sh',
		'set -u',
		'[[ -n "$1" ]] && echo "$1"',
		'cd /tmp',
		'exec "$@"',
		'```',
		'',
		'```sh',
		'echo "hello $name"',
		'```',
	]);
	const found = await problems(text);

	assert.deepEqual(
		found.map((line) => line.replace(/^(\d+: sh: SC\d+) .*/, '$1')),
		['8: sh: SC3010', '9: sh: SC2164'],
		found.join('\n'),
	);
});

test('an angle bracket placeholder in a shell block is rejected', async () => {
	const found = await problems(page(['```sh', 'kubectl get pod <job-pod> -n runner', '```']));

	assert.ok(
		found.some((line) => line.startsWith('2: sh: placeholder <job-pod>')),
		found.join('\n'),
	);
});

test('a hadolint problem is reported at its line in the page', async () => {
	const text = page([
		'```dockerfile',
		'FROM debian:13',
		'RUN apt-get update && apt-get install -y curl',
		'```',
	]);
	const found = await problems(text);

	assert.ok(found.length > 0);
	assert.ok(
		found.every((line) => /^3: dockerfile: DL\d+ /.test(line)),
		found.join('\n'),
	);
});

test("the caller's environment does not change ShellCheck and hadolint results", async () => {
	const saved = { ...process.env };

	process.env.SHELLCHECK_OPTS = '--exclude=SC2086';
	process.env.HADOLINT_IGNORE = 'DL3008,DL3015';

	try {
		const found = await problems(
			page([
				'```sh',
				'echo $1',
				'```',
				'',
				'```dockerfile',
				'FROM debian:13',
				'RUN apt-get update && apt-get install -y curl',
				'```',
			]),
		);

		assert.ok(
			found.some((line) => line.includes('SC2086')),
			found.join('\n'),
		);
		assert.ok(
			found.some((line) => line.includes('DL3008')),
			found.join('\n'),
		);
	} finally {
		delete process.env.SHELLCHECK_OPTS;
		delete process.env.HADOLINT_IGNORE;
		Object.assign(process.env, saved);
	}
});

test('YAML, TOML, JSON and JavaScript blocks that do not parse are reported', async () => {
	const text = page([
		'```yaml',
		'key: [1, 2',
		'```',
		'',
		'```toml',
		'key = ',
		'```',
		'',
		'```json',
		'{ "key": }',
		'```',
		'',
		'```js',
		'sidebar: [...],',
		'```',
	]);
	const found = await problems(text);

	assert.deepEqual(
		found.map((line) => line.split(': ').slice(0, 2).join(': ')),
		['2: yaml', '6: toml', '10: json', '14: js'],
	);
});

test('a YAML block with a duplicate key is reported', async () => {
	const found = await problems(page(['```yaml', 'key: 1', 'key: 2', '```']));

	assert.equal(found.length, 1);
	assert.match(found[0] ?? '', /^\d+: yaml: /);
});

test('a frontmatter example between --- lines passes', async () => {
	const text = page(['```yaml title="frontmatter"', '---', 'title: Page', '---', '```']);

	assert.deepEqual(await problems(text), []);
});

test('a systemd unit with an unknown setting is reported, a valid unit passes', async () => {
	/** @param {string} setting */
	const unit = (setting) =>
		page([
			'```ini title="demo.service"',
			'[Unit]',
			'Description=Demo',
			'',
			'[Service]',
			'ExecStart=/bin/true',
			setting,
			'```',
		]);

	assert.deepEqual(await problems(unit('Restart=always')), []);

	const found = await problems(unit('Restrat=always'));

	assert.equal(found.length, 1);
	assert.match(found[0] ?? '', /^7: ini: .*Restrat/);
});

test('a unit that systemd refuses is reported', async () => {
	const found = await problems(
		page([
			'```ini title="demo.service"',
			'[Unit]',
			'Description=Demo',
			'',
			'[Service]',
			'Type=oneshot',
			'```',
		]),
	);

	assert.ok(found.length > 0);
	assert.ok(
		found.every((line) => /^\d+: ini: .*demo\.service/.test(line)),
		found.join('\n'),
	);
	assert.ok(
		found.some((line) => line.includes('no ExecStart=')),
		found.join('\n'),
	);
});

test('a program or a unit that the lint host lacks is not reported', async () => {
	// The reader's host has them; CI may not.
	const found = await problems(
		page([
			'```ini title="demo.service"',
			'[Unit]',
			'Requires=handbook-missing.socket',
			'',
			'[Service]',
			'ExecStart=/usr/bin/handbook-missing-program',
			'```',
		]),
	);

	assert.deepEqual(found, []);
});

test('a systemd unit is checked without a user session', async () => {
	const runtime = process.env.XDG_RUNTIME_DIR;

	// CI and other hosts without a login session have no runtime directory.
	delete process.env.XDG_RUNTIME_DIR;

	try {
		const found = await problems(
			page([
				'```ini title="demo.service"',
				'[Service]',
				'ExecStart=/bin/true',
				'Restrat=always',
				'```',
			]),
		);

		assert.equal(found.length, 1);
		assert.match(found[0] ?? '', /^4: ini: .*Restrat/);
	} finally {
		if (runtime !== undefined) process.env.XDG_RUNTIME_DIR = runtime;
	}
});

test('text blocks are not checked', async () => {
	assert.deepEqual(await problems(page(['```text', 'echo $1 <name>', '```'])), []);
});
