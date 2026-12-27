#!/usr/bin/env node
// Finds credentials and personal paths in every tracked file and every new file that Git does not
// ignore. The repository is public, so a leak cannot be undone. A problem names the file and the
// line, never the value. Usage: node scripts/lint-secrets.mjs [repository directory]
import { lstatSync, readFileSync, readlinkSync } from 'node:fs';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { ROOT, allFiles } from './files.mjs';

// The token prefixes of GitLab and GitHub. A shorter body, or a body with a run of x, is a
// placeholder in an example.
const TOKEN =
	/(?<![A-Za-z0-9])(?:gl(?:rt|rtr|pat|cbt|dt)-|gh[oprsu]_|github_pat_)(?<body>[\w-]{20,})/g;
const PLACEHOLDER = /x{4}/i;
const PRIVATE_KEY = /-----BEGIN [A-Z ]*PRIVATE KEY(?: BLOCK)?-----/;

// A home directory names its owner. These accounts are examples or belong to a lab VM.
const HOME = /\/home\/(?<account>[A-Za-z_][\w-]*)/g;
const EXAMPLE_ACCOUNTS = [
	'debian',
	'gitlab-runner',
	'gitlab-runner-frontend',
	'gitlab-runner-rehearsal',
	'lab',
	'user',
];

/**
 * The kinds of secrets in one line.
 * @param {string} line
 * @returns {string[]}
 */
function lineProblems(line) {
	const found = [];
	const isToken = [...line.matchAll(TOKEN)].some(
		(match) => !PLACEHOLDER.test(match.groups?.body ?? ''),
	);
	const isPersonal = [...line.matchAll(HOME)].some(
		(match) => !EXAMPLE_ACCOUNTS.includes(match.groups?.account ?? ''),
	);

	if (isToken) found.push('a token');
	if (PRIVATE_KEY.test(line)) found.push('a private key');
	if (isPersonal) found.push('the home directory of a person');

	return found;
}

/**
 * Checks the files of a repository.
 * @param {string} root the repository directory with a trailing slash
 * @returns {{ count: number, problems: string[] }}
 */
export function secretProblems(root) {
	const files = allFiles(root);
	const problems = [];

	for (const file of files) {
		const path = `${root}${file}`;
		const info = lstatSync(path);

		// Git stores the target of a link, and only the commit ID of a nested repository.
		if (!info.isFile() && !info.isSymbolicLink()) continue;

		// latin1 decodes any byte, so that a binary file is searched too.
		const text = info.isSymbolicLink() ? readlinkSync(path) : readFileSync(path, 'latin1');

		for (const [index, line] of text.split('\n').entries()) {
			for (const problem of lineProblems(line)) {
				problems.push(`${file}:${String(index + 1)}: ${problem}. Remove it before you commit`);
			}
		}
	}

	return { count: files.length, problems };
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
	const { count, problems } = secretProblems(
		process.argv[2] ? `${resolve(process.argv[2])}/` : ROOT,
	);

	for (const problem of problems) console.error(problem);
	console.log(`secrets: ${String(count)} files, ${String(problems.length)} problems`);
	process.exitCode = problems.length ? 1 : 0;
}
