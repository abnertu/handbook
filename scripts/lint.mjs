#!/usr/bin/env node
// Runs the formatter check and the linters on the repository files. Each check prints its result.
// Any failed check makes the exit code 1. Usage: node scripts/lint.mjs [check...]
import { spawnSync } from 'node:child_process';
import { ESLint } from 'eslint';
import { ROOT, repoFiles } from './files.mjs';
import { lintCodeBlockFiles } from './lint-code-blocks.mjs';
import { lintMarkdownFiles } from './lint-markdown.mjs';

/**
 * Runs a command in the repository root and reports whether it passed.
 * @param {string} command
 * @param {string[]} args
 * @returns {boolean}
 */
function run(command, args) {
	const result = spawnSync(command, args, { cwd: ROOT, stdio: 'inherit' });

	return result.status === 0;
}

/** @returns {Promise<boolean>} */
async function eslint() {
	const linter = new ESLint({ cwd: ROOT });
	const files = [];

	for (const file of repoFiles()) {
		if (!(await linter.isPathIgnored(file))) files.push(file);
	}

	const results = await linter.lintFiles(files);
	const formatter = await linter.loadFormatter('stylish');
	const problems = results.reduce(
		(sum, result) => sum + result.errorCount + result.warningCount,
		0,
	);

	process.stdout.write(await formatter.format(results));
	console.log(`eslint: ${files.length} files, ${problems} problems`);

	return problems === 0;
}

/** @returns {Promise<boolean>} */
async function markdown() {
	const files = repoFiles().filter((file) => /\.mdx?$/.test(file));
	const problems = await lintMarkdownFiles(files);

	for (const problem of problems) console.error(problem);
	console.log(`markdown: ${String(files.length)} files, ${String(problems.length)} problems`);

	return problems.length === 0;
}

/** @returns {Promise<boolean>} */
async function codeBlocks() {
	const files = repoFiles().filter((file) => /\.mdx?$/.test(file));
	const problems = await lintCodeBlockFiles(files);

	for (const problem of problems) console.error(problem);
	console.log(`code-blocks: ${String(files.length)} files, ${String(problems.length)} problems`);

	return problems.length === 0;
}

/** @type {Record<string, () => boolean | Promise<boolean>>} */
const CHECKS = {
	// ESLint's type-aware rules need the types that astro sync writes to .astro/.
	sync: () => run(`${ROOT}node_modules/.bin/astro`, ['sync']),
	format: () => run('node', ['scripts/format.mjs', '--check']),
	// Type errors in JavaScript, such as a regular expression group that can be undefined.
	typecheck: () => run(`${ROOT}node_modules/.bin/tsc`, ['--noEmit', '-p', 'tsconfig.json']),
	eslint,
	markdown,
	'code-blocks': codeBlocks,
};

const names = process.argv.slice(2);
const selected = names.length ? names : Object.keys(CHECKS);
const failed = [];

for (const name of selected) {
	const check = CHECKS[name];

	if (!check) throw new Error(`unknown check: ${name}. Checks: ${Object.keys(CHECKS).join(', ')}`);

	console.log(`== ${name}`);
	if (!(await check())) failed.push(name);
}

console.log(failed.length ? `lint failed: ${failed.join(', ')}` : 'lint passed');
process.exitCode = failed.length ? 1 : 0;
