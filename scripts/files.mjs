// Lists the repository files that the formatters and linters check.
import { execFileSync } from 'node:child_process';
import { existsSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

export const ROOT = fileURLToPath(new URL('..', import.meta.url));

// Prose linter test inputs stay as written.
const EXCLUDED = ['scripts/fixtures/'];

/**
 * Every tracked file and every new file that Git does not ignore, relative to the root.
 * @param {string} [root] a repository directory with a trailing slash
 * @returns {string[]}
 */
export function allFiles(root = ROOT) {
	const out = execFileSync(
		'git',
		['ls-files', '-z', '--cached', '--others', '--exclude-standard', '--deduplicate'],
		{ cwd: root, encoding: 'utf8' },
	);

	return out
		.split('\0')
		.filter((file) => file && existsSync(`${root}${file}`))
		.sort();
}

/**
 * The files that the formatters and linters check: all files without the test inputs.
 * @returns {string[]}
 */
export function repoFiles() {
	return allFiles().filter((file) => !EXCLUDED.some((prefix) => file.startsWith(prefix)));
}
