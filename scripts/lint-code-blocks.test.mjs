// Tests for scripts/lint-code-blocks.mjs. They run the real ShellCheck, hadolint, quadlet and
// systemd-analyze, so scripts/tools.mjs downloads the pinned tools first.
import assert from 'node:assert/strict';
import { mkdtemp, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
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

test('XML blocks with a duplicate attribute or a mismatched close tag are reported', async () => {
	const text = page([
		'```xml',
		'<domain>',
		'  <name x="1" x="2">vm1</name>',
		'</domain>',
		'```',
		'',
		'```xml',
		'<domain>',
		'  <memory>1024</vcpu>',
		'</domain>',
		'```',
	]);
	const found = await problems(text);

	assert.deepEqual(
		found.map((line) => line.split(': ').slice(0, 2).join(': ')),
		['3: xml', '9: xml'],
	);
});

test('free= names belong to a parse= excerpt, not to a nix file block', async () => {
	const text = page([
		'{/* lab: file=flake.nix check=nix-parse free=pkgs */}',
		'',
		'```nix title="flake.nix"',
		'{ outputs = _: { inherit pkgs; }; }',
		'```',
		'',
		'{/* lab: free=pkgs */}',
		'',
		'```nix',
		'pkgs.hello',
		'```',
	]);
	const found = await problems(text);

	assert.deepEqual(
		found.map((line) => line.split(': ').slice(0, 2).join(': ')),
		['4: nix', '10: nix'],
	);
	assert.match(found[0] ?? '', /free= needs parse=/);
});

test('the Nix parser checks a nix block inside its wrapper, with the names that it declares', async () => {
	const text = page([
		'{/* lab: parse=attrs free=pkgs */}',
		'',
		'```nix',
		'hello = pkgs.hello;',
		'```',
		'',
		'{/* lab: parse=attrs */}',
		'',
		'```nix',
		'hello = pkgs.hello;',
		'```',
		'',
		'```nix',
		'{ a = 1; a = 2; }',
		'```',
	]);
	const found = await problems(text);

	assert.deepEqual(
		found.map((line) => line.split(': ').slice(0, 2).join(': ')),
		['10: nix', '14: nix'],
	);
	assert.match(found[0] ?? '', /undefined variable 'pkgs'/);
});

test('a YAML block with a duplicate key is reported', async () => {
	const found = await problems(page(['```yaml', 'key: 1', 'key: 2', '```']));

	assert.equal(found.length, 1);
	assert.match(found[0] ?? '', /^\d+: yaml: /);
});

test('the Compose merge tags pass and an unknown tag is reported', async () => {
	/** @param {string} tag */
	const compose = (tag) =>
		page(['```yaml', 'services:', '  web:', `    ports: ${tag}`, '      - "8080:8080"', '```']);

	assert.deepEqual(await problems(compose('!override')), []);
	assert.deepEqual(await problems(page(['```yaml', 'ports: !reset []', '```'])), []);

	const found = await problems(compose('!overide'));

	assert.equal(found.length, 1);
	assert.match(found[0] ?? '', /^\d+: yaml: Unresolved tag: !overide/);
});

test('the GitLab CI reference tag passes', async () => {
	const text = page(['```yaml', 'script:', '  - !reference [.node, before_script]', '```']);

	assert.deepEqual(await problems(text), []);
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

test('a Quadlet file is checked with the Quadlet files of its page', async () => {
	/** @param {string} setting */
	const files = (setting) =>
		page([
			'```ini title="web.container"',
			'[Container]',
			'Image=docker.io/library/alpine:3.25',
			'Network=web.network',
			setting,
			'```',
			'',
			'```ini title="web.network"',
			'[Network]',
			'```',
		]);

	// The container names the network that the other block defines.
	assert.deepEqual(await problems(files('PublishPort=8080:8080')), []);

	const found = await problems(files('Imgae=alpine'));

	assert.equal(found.length, 1);
	assert.match(found[0] ?? '', /^1: ini: web\.container: .*'Imgae'/);
});

test('the unit that Quadlet generates is checked by systemd-analyze', async () => {
	const found = await problems(
		page([
			'```ini title="web.container"',
			'[Container]',
			'Image=docker.io/library/alpine:3.25',
			'',
			'[Service]',
			'Restrat=always',
			'```',
		]),
	);

	assert.equal(found.length, 1);
	assert.match(found[0] ?? '', /^1: ini: web\.container: .*Restrat/);
});

test('each version of a Quadlet file on a page is checked', async () => {
	// The later data.volume is the bad one. The later web.container names web.network, which has
	// one version, so each pass also needs the files that have fewer versions.
	const found = await problems(
		page([
			'```ini title="web.container"',
			'[Container]',
			'Image=docker.io/library/alpine:3.25',
			'```',
			'',
			'```ini title="web.network"',
			'[Network]',
			'```',
			'',
			'```ini title="data.volume"',
			'[Volume]',
			'```',
			'',
			'Then:',
			'',
			'```ini title="web.container"',
			'[Container]',
			'Image=docker.io/library/alpine:3.25',
			'Network=web.network',
			'```',
			'',
			'```ini title="data.volume"',
			'[Volume]',
			'Labell=data',
			'```',
		]),
	);

	assert.equal(found.length, 1, found.join('\n'));
	assert.match(found[0] ?? '', /^22: ini: data\.volume: .*'Labell'/);
});

test('a Quadlet file that does not parse is reported, and the other files are still checked', async () => {
	const found = await problems(
		page([
			'```ini title="broken.container"',
			'Image=docker.io/library/alpine:3.25',
			'[Container]',
			'```',
			'',
			'```ini title="web.container"',
			'[Container]',
			'Image=docker.io/library/alpine:3.25',
			'Imgae=alpine',
			'```',
		]),
	);

	assert.equal(found.length, 2, found.join('\n'));
	assert.match(found[0] ?? '', /^1: ini: broken\.container: key file does not start with a group/);
	assert.match(found[1] ?? '', /^6: ini: web\.container: .*'Imgae'/);
});

test('a Quadlet file from which quadlet generates no unit is reported', async () => {
	// An older quadlet skips a file type that it does not know, with no error.
	const directory = await mkdtemp(join(tmpdir(), 'handbook-quadlet-'));
	const fake = join(directory, 'quadlet');
	const saved = process.env.HANDBOOK_QUADLET;

	await writeFile(fake, '#!/bin/sh\nexit 0\n', { mode: 0o755 });
	process.env.HANDBOOK_QUADLET = fake;

	try {
		const found = await problems(
			page(['```ini title="web.pod"', '[Pod]', 'PublishPort=8080:8080', '```']),
		);

		assert.deepEqual(found, [
			'1: ini: web.pod: quadlet generated no unit from this file, so it was not checked',
		]);
	} finally {
		if (saved === undefined) delete process.env.HANDBOOK_QUADLET;
		else process.env.HANDBOOK_QUADLET = saved;
		await rm(directory, { recursive: true });
	}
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
