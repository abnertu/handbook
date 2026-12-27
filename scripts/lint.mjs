#!/usr/bin/env node
// Runs the formatter check and the linters on the repository files. Each check prints its result.
// Any failed check makes the exit code 1. Usage: node scripts/lint.mjs [check...]
import { spawnSync } from 'node:child_process';
import { readFileSync } from 'node:fs';
import { ESLint } from 'eslint';
import { BLANK_LINES, ROOT, pythonFiles, repoFiles, shellFiles } from './files.mjs';
import { lintCodeBlockFiles } from './lint-code-blocks.mjs';
import { lintMarkdownFiles } from './lint-markdown.mjs';
import { secretProblems } from './lint-secrets.mjs';
import { toolPath } from './tools.mjs';
import { xmlError } from './xml.mjs';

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

/** @returns {boolean} */
function css() {
	const files = repoFiles().filter((file) => file.endsWith('.astro'));

	console.log(`css: ${String(files.length)} files`);

	return run(`${ROOT}node_modules/.bin/stylelint`, files);
}

/** @returns {Promise<boolean>} */
async function markdown() {
	const files = repoFiles().filter((file) => /\.mdx?$/.test(file));
	const problems = await lintMarkdownFiles(files);

	for (const problem of problems) console.error(problem);
	console.log(`markdown: ${String(files.length)} files, ${String(problems.length)} problems`);

	return problems.length === 0;
}

/**
 * The relative links and anchors of the Markdown files outside the site. The build checks the pages.
 * @returns {Promise<boolean>}
 */
async function links() {
	const files = repoFiles().filter((file) => /\.mdx?$/.test(file) && !file.startsWith('src/'));
	const args = ['--offline', '--include-fragments', '--no-progress', ...files];

	return run(await toolPath('lychee'), args);
}

/** @returns {Promise<boolean>} */
async function codeBlocks() {
	const files = repoFiles().filter((file) => /\.mdx?$/.test(file));
	const problems = await lintCodeBlockFiles(files);

	for (const problem of problems) console.error(problem);
	console.log(`code-blocks: ${String(files.length)} files, ${String(problems.length)} problems`);

	return problems.length === 0;
}

/** @returns {boolean} */
function xml() {
	const files = repoFiles().filter((file) => file.endsWith('.svg'));
	let problems = 0;

	for (const file of files) {
		const error = xmlError(readFileSync(`${ROOT}${file}`, 'utf8'));

		if (!error) continue;

		console.error(`${file}:${String(error.line)}: ${error.message}`);
		problems += 1;
	}

	console.log(`xml: ${String(files.length)} files, ${String(problems)} problems`);

	return problems === 0;
}

/** @returns {Promise<boolean>} */
async function actionlint() {
	const files = repoFiles().filter((file) => /^\.github\/workflows\/[^/]+\.yml$/.test(file));
	// actionlint checks the run scripts with the pinned ShellCheck; without it, actionlint skips them.
	// -pyflakes= turns off the Python check, which would depend on the host's packages.
	const args = ['-shellcheck', await toolPath('shellcheck'), '-pyflakes=', ...files];
	const result = spawnSync(await toolPath('actionlint'), args, {
		cwd: ROOT,
		// The user's .shellcheckrc must not change the result.
		env: { ...process.env, SHELLCHECK_OPTS: '--norc' },
		stdio: 'inherit',
	});

	console.log(`actionlint: ${String(files.length)} files, exit code ${String(result.status)}`);

	return result.status === 0;
}

/** @returns {Promise<boolean>} */
async function python() {
	const files = pythonFiles();
	const linted = run(await toolPath('ruff'), ['check', '--no-cache', ...files]);
	const spaced = run('python3', [BLANK_LINES, ...files]);
	// The names of the files, because pyright passes when its configuration matches no file.
	const typed = run(`${ROOT}node_modules/.bin/pyright`, files);

	console.log(`python: ${String(files.length)} files`);

	return linted && spaced && typed;
}

/** @returns {Promise<boolean>} */
async function shellcheck() {
	const files = shellFiles();
	// -x follows a sourced file. The user's .shellcheckrc must not change the result.
	const args = ['--norc', '-x', '--source-path=SCRIPTDIR', ...files];
	const passed = run(await toolPath('shellcheck'), args);

	console.log(`shellcheck: ${String(files.length)} files`);

	return passed;
}

/**
 * The verification block of each guide and lab, and the directives and the banned phrases that the
 * writing guide lists.
 * @returns {boolean}
 */
function lab() {
	const results = ['guide', 'verify'].map((name) =>
		run('python3', ['tools/lab/format-check.py', name]),
	);

	return !results.includes(false);
}

/** @returns {boolean} */
function secrets() {
	const { count, problems } = secretProblems(ROOT);

	for (const problem of problems) console.error(problem);
	console.log(`secrets: ${String(count)} files, ${String(problems.length)} problems`);

	return problems.length === 0;
}

// Each file has a linter, or a reason in UNLINTED. A new language without a linter fails here,
// because ESLint and the other tools skip a file that they do not know.
const LINTERS = [
	{ pattern: /^\.github\/workflows\/[^/]+\.yml$/, linter: 'actionlint' },
	{ pattern: /\.astro$/, linter: 'eslint, css' },
	{ pattern: /\.(mjs|ts|json)$/, linter: 'eslint' },
	{ pattern: /\.mdx?$/, linter: 'markdown, code-blocks, prose' },
	{ pattern: /\.py$/, linter: 'python' },
	{ pattern: /\.svg$/, linter: 'xml' },
];

/** @type {Partial<Record<string, string>>} */
const UNLINTED = {
	'.editorconfig': 'a list of editor settings',
	'.gitattributes': 'a list of Git attributes',
	'.gitignore': 'a list of ignored paths',
	'.nvmrc': 'a Node.js version',
	LICENSE: 'a standard license text',
	'LICENSE-CONTENT': 'a standard license text',
	'.prettierignore': 'a list of ignored paths',
	'package-lock.json': 'written by npm',
	'ruff.toml': 'ruff rejects an unknown setting',
	[BLANK_LINES]: 'a copy of a file that has its own checks',
	'tools/lab/keys/arch-boxes.asc': 'a public key',
};

// Binary images have no text to lint. .prettierignore lists the same extensions.
const BINARY_IMAGE = /\.(avif|gif|ico|jpe?g|png|webp)$/;

function coverage() {
	const shell = new Set(shellFiles());
	const missing = repoFiles().filter(
		(file) =>
			!shell.has(file) &&
			!UNLINTED[file] &&
			!BINARY_IMAGE.test(file) &&
			!LINTERS.some(({ pattern }) => pattern.test(file)),
	);

	for (const file of missing) console.error(`${file}: no linter. Add one in scripts/lint.mjs`);
	console.log(`coverage: ${String(missing.length)} files without a linter`);

	return missing.length === 0;
}

/** @type {Record<string, () => boolean | Promise<boolean>>} */
const CHECKS = {
	secrets,
	// ESLint's type-aware rules need the types that astro sync writes to .astro/.
	sync: () => run(`${ROOT}node_modules/.bin/astro`, ['sync']),
	format: () => run('node', ['scripts/format.mjs', '--check']),
	// Type errors, such as a regular expression group that can be undefined. tsc skips .astro files.
	typecheck: () => run(`${ROOT}node_modules/.bin/astro`, ['check']),
	eslint,
	css,
	markdown,
	links,
	'code-blocks': codeBlocks,
	xml,
	python,
	shellcheck,
	actionlint,
	lab,
	prose: () => run('node', ['scripts/lint-prose.mjs']),
	coverage,
};

const names = process.argv.slice(2);
const selected = names.length ? names : Object.keys(CHECKS);
const failed = [];

for (const name of selected) {
	const check = CHECKS[name];

	if (!check) throw new Error(`unknown check: ${name}. Checks: ${Object.keys(CHECKS).join(', ')}`);

	console.log(`== ${name}`);

	try {
		if (!(await check())) failed.push(name);
	} catch (error) {
		// A check that cannot run, such as a failed tool download, fails alone. The others still run.
		console.error(`${name}: ${error instanceof Error ? error.message : String(error)}`);
		failed.push(name);
	}
}

console.log(failed.length ? `lint failed: ${failed.join(', ')}` : 'lint passed');
process.exitCode = failed.length ? 1 : 0;
