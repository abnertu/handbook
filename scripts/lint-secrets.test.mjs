// Tests for scripts/lint-secrets.mjs. They run it on a temporary repository. Each secret is built
// at run time, so that this file passes the scan.
import assert from 'node:assert/strict';
import { execFileSync, spawnSync } from 'node:child_process';
import { randomBytes } from 'node:crypto';
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { afterEach, beforeEach, test } from 'node:test';
import { fileURLToPath } from 'node:url';

const SCRIPT = fileURLToPath(new URL('lint-secrets.mjs', import.meta.url));
let repo = '';

beforeEach(() => {
	repo = mkdtempSync(join(tmpdir(), 'lint-secrets-'));
	execFileSync('git', ['init', '-q', repo]);
});

afterEach(() => {
	rmSync(repo, { force: true, recursive: true });
});

/** Runs the scan on the temporary repository. */
function scan() {
	const result = spawnSync(process.execPath, [SCRIPT, repo], { encoding: 'utf8' });

	return { output: result.stdout + result.stderr, status: result.status };
}

/** A random value with the length of a short token. It holds no x, so it is no placeholder. */
const body = () => randomBytes(10).toString('hex');

const SECRETS = {
	'glrt- token': () => `glrt-${body()}`,
	'glpat- token': () => `glpat-${body()}`,
	'ghp_ token': () => `ghp_${body()}`,
	'gho_ token': () => `gho_${body()}`,
	'ghs_ token': () => `ghs_${body()}`,
	'github_pat_ token': () => `github_pat_${body()}`,
	'private key header': () => `-----BEGIN ${['OPENSSH', 'PRIVATE'].join(' ')} KEY-----`,
	'personal home path': () => ['', 'home', `p${body()}`, 'notes'].join('/'),
};

for (const [name, build] of Object.entries(SECRETS)) {
	test(`a ${name} fails with its file and line, without the value`, () => {
		const secret = build();

		writeFileSync(join(repo, 'page.mdx'), `First line.\ntoken = "${secret}"\n`);

		const { output, status } = scan();

		assert.equal(status, 1, output);
		assert.match(output, /^page\.mdx:2: /m);
		assert.ok(!output.includes(secret));
	});
}

test('a tracked file and a new file are scanned, an ignored file is not', () => {
	for (const name of ['tracked.txt', 'new.txt', 'ignored.txt']) {
		writeFileSync(join(repo, name), `glrt-${body()}\n`);
	}

	writeFileSync(join(repo, '.gitignore'), 'ignored.txt\n');
	execFileSync('git', ['-C', repo, 'add', 'tracked.txt']);

	const { output } = scan();

	assert.match(output, /^tracked\.txt:1: /m);
	assert.match(output, /^new\.txt:1: /m);
	assert.doesNotMatch(output, /^ignored\.txt/m);
});

test('the placeholders of the pages pass', () => {
	const lines = [
		'A token starts with `glrt-`, `glrtr-` or `github_pat_`.',
		'token = "glrt-REDACTED"',
		'CI_SERVER_TOKEN=glrt-example',
		'glrt-<token> and glpat-...',
		`ghp_${'x'.repeat(36)}`,
		'/home/lab/gitlab-ca.crt and /home/gitlab-runner/builds and /home/$RUNNER_USER',
	];

	writeFileSync(join(repo, 'page.mdx'), lines.join('\n'));

	const { output, status } = scan();

	assert.equal(status, 0, output);
});
