// Checks the code blocks in Markdown and MDX pages, and reports each problem at its line in the
// page. ShellCheck checks sh, hadolint checks dockerfile and systemd-analyze checks ini units. A
// parser checks yaml, toml, json and js. Other languages, such as text, stay unchecked.
import { spawnSync } from 'node:child_process';
import { mkdir, mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import * as espree from 'espree';
import { parse as parseToml } from 'smol-toml';
import { visit } from 'unist-util-visit';
import { parseAllDocuments } from 'yaml';
import { ROOT } from './files.mjs';
import { describeError, markdownParser, PLACEHOLDER } from './markdown.mjs';
import { toolPath } from './tools.mjs';

/** @typedef {import('mdast').Code} Code */

/**
 * ShellCheck options. The tools get no config file, so the result does not depend on the
 * directory or on the user's home. Readers type the commands in an interactive shell, where
 * `cd ... || exit` (SC2164) would close their terminal. `which` is not installed everywhere.
 */
export const SHELLCHECK_ARGS = [
	'--norc',
	'--shell=bash',
	'--severity=style',
	'--enable=avoid-nullary-conditions,deprecate-which',
	'--exclude=SC2164',
	'--format=json1',
];

/**
 * ShellCheck options for a block that starts with `#!`. The block is a script file: its first line
 * names the shell, and nobody types it in a terminal, so SC2164 applies.
 */
export const SHELLCHECK_SCRIPT_ARGS = SHELLCHECK_ARGS.filter(
	(arg) => arg !== '--shell=bash' && arg !== '--exclude=SC2164',
);

/** hadolint options. The empty config file replaces the user's and the directory's config. */
export const HADOLINT_ARGS = ['--format', 'json', '--no-color', '--failure-threshold', 'style'];

/** systemd-analyze options. --man=no skips the check that the documentation exists. */
export const SYSTEMD_ARGS = ['--user', 'verify', '--man=no'];

/**
 * The page line of the first line of a code block's content.
 * @param {Code} node
 */
const firstLine = (node) => (node.position?.start.line ?? 0) + 1;

/**
 * The value of title="..." in a code block's meta.
 * @param {Code} node
 */
const titleOf = (node) => /title="([^"]*)"/.exec(node.meta ?? '')?.[1];

/**
 * @param {unknown} error
 */
const reasonOf = (error) => (error instanceof Error ? error.message : String(error)).split('\n')[0];

/**
 * Parses a tool's JSON output. Other output, such as a warning before the JSON, fails.
 * @param {string} tool
 * @param {string} text
 * @returns {unknown}
 */
function parseOutput(tool, text) {
	try {
		return JSON.parse(text);
	} catch {
		throw new Error(`${tool}: output is not JSON: ${text.split('\n')[0] ?? ''}`);
	}
}

/**
 * Reads the findings in a tool's JSON output. A changed output format fails, so that it cannot
 * hide the findings.
 * @param {string} tool
 * @param {unknown} value
 * @returns {{ line: number, code: string, message: string }[]}
 */
function findings(tool, value) {
	if (!Array.isArray(value)) throw new Error(`${tool}: unexpected JSON output`);

	return /** @type {unknown[]} */ (value).map((item) => {
		if (
			typeof item !== 'object' ||
			item === null ||
			!('line' in item && typeof item.line === 'number') ||
			!('code' in item && (typeof item.code === 'string' || typeof item.code === 'number')) ||
			!('message' in item && typeof item.message === 'string')
		) {
			throw new Error(`${tool}: unexpected JSON output`);
		}

		return { line: item.line, code: String(item.code), message: item.message };
	});
}

/**
 * Runs a tool with input on stdin. Fails when the tool cannot run.
 * @param {string} command
 * @param {string[]} args
 * @param {string} input
 * @param {Record<string, string>} [env] variables to add
 */
function runTool(command, args, input, env = {}) {
	// SHELLCHECK_OPTS and the HADOLINT_ variables change the rules, so local results would differ
	// from CI.
	const inherited = Object.entries(process.env).filter(
		([key]) => key !== 'SHELLCHECK_OPTS' && !key.startsWith('HADOLINT_'),
	);
	const result = spawnSync(command, args, {
		encoding: 'utf8',
		env: { ...Object.fromEntries(inherited), ...env },
		input,
	});

	if (result.error) throw new Error(`${command}: ${result.error.message}`, { cause: result.error });

	return result;
}

/**
 * Checks the sh blocks of a page. The blocks that the reader types are one script, because later
 * blocks use the variables and functions that earlier blocks define. A block that starts with `#!`
 * is a script file of its own, so ShellCheck checks it alone.
 * @param {string} file
 * @param {Code[]} blocks
 * @param {string[]} problems
 */
async function checkShell(file, blocks, problems) {
	const isScript = (/** @type {Code} */ node) => node.value.startsWith('#!');

	await checkScript(
		file,
		blocks.filter((node) => !isScript(node)),
		SHELLCHECK_ARGS,
		problems,
	);

	for (const node of blocks.filter(isScript)) {
		await checkScript(file, [node], SHELLCHECK_SCRIPT_ARGS, problems);
	}
}

/**
 * Checks sh blocks as one script with ShellCheck.
 * @param {string} file
 * @param {Code[]} blocks
 * @param {string[]} args ShellCheck options
 * @param {string[]} problems
 */
async function checkScript(file, blocks, args, problems) {
	/** @type {string[]} */
	const script = [];
	/** @type {number[]} */
	const lines = [];

	for (const node of blocks) {
		const first = firstLine(node);

		for (const [offset, line] of node.value.split('\n').entries()) {
			script.push(line);
			lines.push(first + offset);

			for (const match of line.matchAll(PLACEHOLDER)) {
				problems.push(
					`${file}:${String(first + offset)}: sh: placeholder ${match[0]}: use a variable or a real value`,
				);
			}
		}
	}

	if (!script.length) return;

	const result = runTool(await toolPath('shellcheck'), [...args, '-'], script.join('\n'));
	/** @type {unknown} */
	const report = parseOutput('shellcheck', result.stdout);
	const comments =
		report && typeof report === 'object' && 'comments' in report ? report.comments : 0;

	for (const comment of findings('shellcheck', comments)) {
		const line = lines[comment.line - 1] ?? 0;

		problems.push(`${file}:${String(line)}: sh: SC${comment.code} ${comment.message}`);
	}
}

/**
 * @param {string} file
 * @param {Code} node
 * @param {string} config an empty hadolint config file
 * @param {string[]} problems
 */
async function checkDockerfile(file, node, config, problems) {
	const args = [...HADOLINT_ARGS, '--config', config, '-'];
	const result = runTool(await toolPath('hadolint'), args, `${node.value}\n`);
	/** @type {unknown} */
	const report = parseOutput('hadolint', result.stdout);

	for (const item of findings('hadolint', report)) {
		const line = firstLine(node) + item.line - 1;

		problems.push(`${file}:${String(line)}: dockerfile: ${item.code} ${item.message}`);
	}
}

/**
 * @param {string} file
 * @param {Code} node
 * @param {string} directory a temporary directory for the unit file
 * @param {string[]} problems
 */
async function checkUnit(file, node, directory, problems) {
	const name = titleOf(node);
	const start = firstLine(node) - 1;

	if (!name || !/^[\w@.-]+\.(service|socket|timer|path|mount|target)$/.test(name)) {
		problems.push(`${file}:${String(start)}: ini: name the unit file with title="<name>.service"`);

		return;
	}

	const path = join(directory, name);

	// The user manager needs a runtime directory. A host without a login session, such as CI, has
	// none, and an own directory keeps the check apart from the user's session.
	const runtime = join(directory, 'runtime');

	await mkdir(runtime, { mode: 0o700, recursive: true });
	await writeFile(path, `${node.value}\n`);

	const result = runTool('systemd-analyze', [...SYSTEMD_ARGS, path], '', {
		XDG_RUNTIME_DIR: runtime,
	});
	// The output also lists other units' problems, so only lines that name this unit count: a
	// warning names the file, and an error that makes systemd refuse the unit names the unit.
	const output = `${result.stdout}\n${result.stderr}`;
	const lines = output
		.split('\n')
		.filter(
			(line) =>
				line.includes(path) || line.startsWith(`${name}: `) || line.includes(`Unit ${name} `),
		)
		// The reader's host has the programs and the units that the unit needs. The lint host, such
		// as CI, may not.
		.filter(
			(line) =>
				!/: Command \S+ is not executable: No such file or directory$/.test(line) &&
				!/: Failed to create \S+: Unit \S+ not found\.$/.test(line),
		);

	// A failure that names no unit, such as a manager that cannot start, means nothing was checked.
	if (result.status !== 0 && !output.includes(name)) {
		const reason = output.trim().split('\n')[0] ?? '';

		problems.push(
			`${file}:${String(start)}: ini: systemd-analyze did not check the unit: ${reason}`,
		);

		return;
	}

	for (const line of lines) {
		const unitLine = line.startsWith(`${path}:`)
			? Number(line.slice(path.length + 1).split(':')[0])
			: 0;
		const message = line.replace(`${path}:${String(unitLine)}: `, '').replaceAll(path, name);

		problems.push(`${file}:${String(start + unitLine)}: ini: ${message}`);
	}
}

/**
 * @param {string} file
 * @param {Code} node
 * @param {string[]} problems
 */
function checkParse(file, node, problems) {
	const first = firstLine(node);

	/** @param {number} line @param {string} message */
	const report = (line, message) => {
		problems.push(`${file}:${String(first + line - 1)}: ${node.lang ?? ''}: ${message}`);
	};

	try {
		if (node.lang === 'yaml') {
			const documents = [parseAllDocuments(node.value, { uniqueKeys: true })].flat();

			for (const document of documents) {
				for (const error of [...document.errors, ...document.warnings]) {
					report(error.linePos?.[0].line ?? 1, error.message.split('\n')[0] ?? '');
				}
			}
		} else if (node.lang === 'toml') {
			parseToml(node.value);
		} else if (node.lang === 'json') {
			JSON.parse(node.value);
		} else if (node.lang === 'js') {
			espree.parse(node.value, { ecmaVersion: 'latest', sourceType: 'module' });
		}
	} catch (error) {
		/** @type {{ line?: number, lineNumber?: number }} */
		const where = error instanceof Object ? error : {};

		report(where.line ?? where.lineNumber ?? 1, reasonOf(error) ?? '');
	}
}

/**
 * Returns one line for each problem in the code blocks of a page: `file:line: lang: message`.
 * @param {string} file the path to report
 * @param {string} text the page
 * @returns {Promise<string[]>}
 */
export async function lintCodeBlocks(file, text) {
	/** @type {import('mdast').Root} */
	let tree;

	try {
		tree = markdownParser(file.endsWith('.mdx')).parse(text);
	} catch (error) {
		return [describeError(file, error)];
	}

	/** @type {Code[]} */
	const blocks = [];

	visit(tree, 'code', (node) => {
		blocks.push(node);
	});

	/** @type {string[]} */
	const problems = [];
	const directory = await mkdtemp(join(tmpdir(), 'handbook-code-blocks-'));

	try {
		const config = join(directory, 'hadolint.yaml');

		await writeFile(config, '{}\n');
		await checkShell(
			file,
			blocks.filter((node) => node.lang === 'sh'),
			problems,
		);

		for (const node of blocks) {
			if (node.lang === 'dockerfile') await checkDockerfile(file, node, config, problems);
			else if (node.lang === 'ini') await checkUnit(file, node, join(directory, 'units'), problems);
			else checkParse(file, node, problems);
		}
	} catch (error) {
		// A tool that cannot run or that prints unexpected output fails the check at this page.
		throw new Error(describeError(file, error), { cause: error });
	} finally {
		await rm(directory, { force: true, recursive: true });
	}

	return problems.sort((a, b) => lineOf(a) - lineOf(b));
}

/** @param {string} problem */
const lineOf = (problem) => Number(/^[^:]*:(\d+):/.exec(problem)?.[1] ?? 0);

/**
 * Checks the code blocks of the given repository files.
 * @param {string[]} files
 * @returns {Promise<string[]>}
 */
export async function lintCodeBlockFiles(files) {
	/** @type {string[]} */
	const problems = [];

	for (const file of files) {
		problems.push(...(await lintCodeBlocks(file, await readFile(`${ROOT}${file}`, 'utf8'))));
	}

	return problems;
}
