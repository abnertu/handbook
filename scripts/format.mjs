#!/usr/bin/env node
// Formats every repository file. With --check, lists unformatted files and exits 1.
// Prettier formats the files that .prettierignore does not list. Markdown and MDX use
// scripts/format-markdown.mjs, Python files ruff, and shell scripts shfmt. A file with no formatter
// fails. Without --check, ESLint and scripts/blank-lines.py then add the blank lines between
// blocks, which the formatters keep but do not add. The linters check those lines.
import { spawnSync } from 'node:child_process';
import { readFile, writeFile } from 'node:fs/promises';
import { ESLint } from 'eslint';
import * as prettier from 'prettier';
import { BLANK_LINES, ROOT, pythonFiles, repoFiles, shellFiles } from './files.mjs';
import { formatMarkdown } from './format-markdown.mjs';
import { describeError } from './markdown.mjs';
import { toolPath } from './tools.mjs';
import { xmlError } from './xml.mjs';

const check = process.argv.includes('--check');
const ignorePath = `${ROOT}.prettierignore`;
const python = new Set(pythonFiles());
const shell = new Set(shellFiles());
/** @type {string[]} */
const problems = [];
let count = 0;

/**
 * Formats a text with a command that reads stdin and writes stdout.
 * @param {string} tool
 * @param {string[]} args
 * @param {string} text
 * @returns {Promise<string>}
 */
async function pipe(tool, args, text) {
	const result = spawnSync(await toolPath(tool), args, {
		cwd: ROOT,
		encoding: 'utf8',
		input: text,
	});

	if (result.status !== 0) throw new Error(result.stderr.trim());

	return result.stdout;
}

/**
 * Returns the formatted text, or undefined for a file that .prettierignore lists.
 * @param {string} file
 * @param {string} text
 * @returns {Promise<string | undefined>}
 */
async function format(file, text) {
	if (/\.mdx?$/.test(file)) return formatMarkdown(file, text);
	if (python.has(file)) return pipe('ruff', ['format', '--stdin-filename', file, '-'], text);
	// shfmt finds its options in .editorconfig by the file name.
	if (shell.has(file)) return pipe('shfmt', ['--filename', file, '-'], text);

	const path = `${ROOT}${file}`;
	const info = await prettier.getFileInfo(path, { ignorePath, resolveConfig: true });

	if (info.ignored) return undefined;

	if (!info.inferredParser) {
		throw new Error(`${file}: no formatter. Add one, or list the file in .prettierignore`);
	}

	// Prettier can drop a mismatched close tag, for example <b></c> becomes <b />. Stop before the file
	// changes.
	if (info.inferredParser === 'xml') {
		const error = xmlError(text);

		if (error) throw new Error(`${file}:${String(error.line)}: ${error.message}`);
	}

	const options = await prettier.resolveConfig(path);

	return prettier.format(text, { ...options, filepath: path });
}

for (const file of repoFiles()) {
	const text = await readFile(`${ROOT}${file}`, 'utf8');
	let out;

	try {
		out = await format(file, text);
	} catch (error) {
		problems.push(describeError(file, error));
		continue;
	}

	if (out === undefined) continue;

	count += 1;
	if (out === text) continue;

	if (check) {
		problems.push(`${file}: not formatted. Run npm run format`);
	} else {
		await writeFile(`${ROOT}${file}`, out);
		console.log(`formatted ${file}`);
	}
}

if (!check) {
	const linter = new ESLint({
		cwd: ROOT,
		fix: true,
		ruleFilter: ({ ruleId }) => ruleId.startsWith('@stylistic/'),
	});
	const files = [];

	for (const file of repoFiles()) {
		if (!(await linter.isPathIgnored(file))) files.push(file);
	}

	const results = await linter.lintFiles(files);

	await ESLint.outputFixes(results);

	for (const result of results.filter((item) => item.output !== undefined)) {
		console.log(`added blank lines to ${result.filePath.slice(ROOT.length)}`);
	}
}

if (!check) {
	const result = spawnSync('python3', [BLANK_LINES, '--fix', ...python], {
		cwd: ROOT,
		stdio: 'inherit',
	});

	if (result.status !== 0) problems.push(`${BLANK_LINES}: exit code ${String(result.status)}`);
}

for (const problem of problems) console.error(problem);
console.log(`format: ${count} files, ${problems.length} problems`);
process.exitCode = problems.length ? 1 : 0;
