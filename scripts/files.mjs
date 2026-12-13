// Lists the repository files that the formatters and linters check.
import { execFileSync } from 'node:child_process';
import { existsSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

export const ROOT = fileURLToPath(new URL('..', import.meta.url));

// Prose linter test inputs stay as written.
const EXCLUDED = ['scripts/fixtures/'];

/**
 * Tracked files and new files that Git does not ignore, relative to ROOT.
 * @returns {string[]}
 */
export function repoFiles() {
	const out = execFileSync(
		'git',
		['ls-files', '-z', '--cached', '--others', '--exclude-standard', '--deduplicate'],
		{ cwd: ROOT, encoding: 'utf8' },
	);

	return out
		.split('\0')
		.filter((file) => file && existsSync(`${ROOT}${file}`))
		.filter((file) => !EXCLUDED.some((prefix) => file.startsWith(prefix)))
		.sort();
}
