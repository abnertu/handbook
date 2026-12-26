// Checks the code blocks in Markdown and MDX pages, and reports each problem at its line in the
// page. ShellCheck checks sh, hadolint checks dockerfile and systemd-analyze checks ini units.
// Podman's quadlet checks ini Quadlet files, and systemd-analyze the units that it generates. A
// parser checks yaml, toml, json, js and xml, and the Nix parser checks nix. Other languages, such
// as text, stay unchecked.
import { spawnSync } from 'node:child_process';
import { existsSync } from 'node:fs';
import { mkdir, mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { basename, join } from 'node:path';
import * as espree from 'espree';
import { parse as parseToml } from 'smol-toml';
import { visit } from 'unist-util-visit';
import { parseAllDocuments } from 'yaml';
import { ROOT } from './files.mjs';
import { describeError, markdownParser, PLACEHOLDER } from './markdown.mjs';
import { nixError, nixWrapper } from './nix.mjs';
import { toolPath } from './tools.mjs';
import { xmlError } from './xml.mjs';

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

/** File names of the systemd units that systemd-analyze checks. */
const UNIT = /^[\w@.-]+\.(service|socket|timer|path|mount|target)$/;

/** File names of the Quadlet files that Podman's quadlet turns into systemd units. */
const QUADLET = /^[\w@.-]+\.(container|volume|network|pod|kube|image|build)$/;

/** Where distributions install quadlet: Arch Linux, then Debian and Ubuntu. */
const QUADLET_PATHS = ['/usr/lib/podman/quadlet', '/usr/libexec/podman/quadlet'];

/**
 * The quadlet program: HANDBOOK_QUADLET when set, as on a host that installs Podman elsewhere,
 * otherwise the first of QUADLET_PATHS that exists.
 * @returns {string}
 */
function quadletPath() {
	const own = process.env.HANDBOOK_QUADLET;

	if (own) {
		if (!existsSync(own)) throw new Error(`HANDBOOK_QUADLET names ${own}, which does not exist`);

		return own;
	}

	const found = QUADLET_PATHS.find((path) => existsSync(path));

	if (!found) {
		throw new Error(
			`quadlet is not installed in ${QUADLET_PATHS.join(' or ')}; set HANDBOOK_QUADLET to its path`,
		);
	}

	return found;
}

/**
 * Runs systemd-analyze on one unit. Returns each problem with its line in the unit, or 0 when the
 * problem names no line.
 * @param {string} name the unit's file name
 * @param {string} content
 * @param {string} directory a temporary directory for the unit file
 * @returns {Promise<{ line: number, message: string }[]>}
 */
async function verifyUnit(name, content, directory) {
	const path = join(directory, name);

	// The user manager needs a runtime directory. A host without a login session, such as CI, has
	// none, and an own directory keeps the check apart from the user's session.
	const runtime = join(directory, 'runtime');

	await mkdir(runtime, { mode: 0o700, recursive: true });
	await writeFile(path, content);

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

		return [{ line: 0, message: `systemd-analyze did not check the unit: ${reason}` }];
	}

	return lines.map((line) => {
		const unitLine = line.startsWith(`${path}:`)
			? Number(line.slice(path.length + 1).split(':')[0])
			: 0;

		return {
			line: unitLine,
			message: line.replace(`${path}:${String(unitLine)}: `, '').replaceAll(path, name),
		};
	});
}

/**
 * @param {string} file
 * @param {Code} node
 * @param {string} directory a temporary directory for the unit file
 * @param {string[]} problems
 */
async function checkUnit(file, node, directory, problems) {
	const name = titleOf(node) ?? '';
	const start = firstLine(node) - 1;

	for (const { line, message } of await verifyUnit(name, `${node.value}\n`, directory)) {
		problems.push(`${file}:${String(start + line)}: ini: ${message}`);
	}
}

/**
 * Checks the Quadlet files of a page together, because one file can name another, as a container
 * names its network. A page can show a file and then its edited version under the same title, so
 * each pass holds one version of each title: pass n holds the n-th version, or the last earlier
 * one, and reports only the blocks that are the n-th version. A problem is reported at the first
 * line of the block, since quadlet gives no line in the Quadlet file.
 * @param {string} file
 * @param {Code[]} nodes
 * @param {string} directory a temporary directory for the files
 * @param {string[]} problems
 */
async function checkQuadlet(file, nodes, directory, problems) {
	if (nodes.length === 0) return;

	const quadlet = quadletPath();
	/** @type {Map<string, Code[]>} */
	const versions = new Map();

	for (const node of nodes) {
		const name = titleOf(node) ?? '';

		versions.set(name, [...(versions.get(name) ?? []), node]);
	}

	const passes = Math.max(...[...versions.values()].map((list) => list.length));

	for (let pass = 0; pass < passes; pass += 1) {
		/** @type {Map<string, { node: Code, own: boolean }>} */
		const files = new Map();

		for (const [name, list] of versions) {
			const index = Math.min(pass, list.length - 1);
			const node = list[index];

			if (node) files.set(name, { node, own: index === pass });
		}

		await quadletPass(quadlet, file, files, join(directory, `quadlet-${String(pass)}`), problems);
	}
}

/**
 * Runs one quadlet dry run on a set of Quadlet files. quadlet reports the keys and the references
 * that it rejects. systemd-analyze then checks each unit that quadlet generates, because quadlet
 * copies [Unit] and [Service] without a check. A file that yields no unit and no error was not
 * checked, as when an older quadlet skips a file type, so it is reported too.
 * @param {string} quadlet
 * @param {string} file
 * @param {Map<string, { node: Code, own: boolean }>} files
 * @param {string} directory
 * @param {string[]} problems
 */
async function quadletPass(quadlet, file, files, directory, problems) {
	const source = join(directory, 'source');

	await mkdir(source, { recursive: true });

	for (const [name, { node }] of files) await writeFile(join(source, name), `${node.value}\n`);

	/** @param {string} name @param {string} message */
	const report = (name, message) => {
		const entry = files.get(name);

		if (entry?.own)
			problems.push(`${file}:${String(firstLine(entry.node) - 1)}: ini: ${name}: ${message}`);
	};

	const left = new Set(files.keys());
	let result = runTool(quadlet, ['-dryrun', '-user'], '', { QUADLET_UNIT_DIRS: source });

	// quadlet parses no file when one file fails to load, so that file is reported and left out.
	for (;;) {
		const failed = [...result.stderr.matchAll(/error loading "([^"]+)", (.*)$/gm)].filter(
			([, path = '']) => left.has(basename(path)),
		);

		if (failed.length === 0) break;

		for (const [, path = '', message = ''] of failed) {
			const name = basename(path);

			report(name, message);
			left.delete(name);
			await rm(join(source, name));
		}

		if (left.size === 0) return;

		result = runTool(quadlet, ['-dryrun', '-user'], '', { QUADLET_UNIT_DIRS: source });
	}

	const rejected = [...result.stderr.matchAll(/converting "([^"]+)": (.*)$/gm)];

	for (const [, name = '', message = ''] of rejected) {
		report(name, message.replaceAll(join(source, name), name));
		left.delete(name);
	}

	if (result.status !== 0 && rejected.length === 0) {
		throw new Error(`quadlet: ${result.stderr.trim().split('\n').at(-1) ?? ''}`);
	}

	// The dry run prints each generated unit after a ---<name>--- line.
	const parts = result.stdout.split(/^---(\S+)---$/m);

	for (let index = 1; index < parts.length; index += 2) {
		const unit = parts[index] ?? '';
		const content = parts[index + 1] ?? '';
		const name = basename(/^SourcePath=(.*)$/m.exec(content)?.[1] ?? '');

		left.delete(name);

		for (const { message } of await verifyUnit(unit, content, join(directory, 'units'))) {
			report(name, message);
		}
	}

	for (const name of left)
		report(name, 'quadlet generated no unit from this file, so it was not checked');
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
					if (knownTag(error)) continue;

					report(error.linePos?.[0].line ?? 1, error.message.split('\n')[0] ?? '');
				}
			}
		} else if (node.lang === 'toml') {
			parseToml(node.value);
		} else if (node.lang === 'json') {
			JSON.parse(node.value);
		} else if (node.lang === 'js') {
			espree.parse(node.value, { ecmaVersion: 'latest', sourceType: 'module' });
		} else if (node.lang === 'xml') {
			const error = xmlError(node.value);

			if (error) report(error.line, error.message);
		}
	} catch (error) {
		/** @type {{ line?: number, lineNumber?: number }} */
		const where = error instanceof Object ? error : {};

		report(where.line ?? where.lineNumber ?? 1, reasonOf(error) ?? '');
	}
}

/**
 * @param {string} file
 * @param {Code} node
 * @param {import('./nix.mjs').NixWrapper} wrapper
 * @param {string[]} problems
 */
function checkNix(file, node, wrapper, problems) {
	/** @type {{ line: number, message: string } | undefined} */
	let found;

	try {
		found = nixError(node.value, wrapper);
	} catch (error) {
		// A bad directive is a problem of the page. A missing nix-instantiate fails the check.
		if (error instanceof Error && error.message.startsWith('nix-instantiate:')) throw error;

		found = { line: 1, message: reasonOf(error) ?? '' };
	}

	if (found)
		problems.push(`${file}:${String(firstLine(node) + found.line - 1)}: nix: ${found.message}`);
}

/**
 * Tags that an application defines for its own YAML files. The Compose merge tags remove or
 * replace a value of an earlier file (https://docs.docker.com/reference/compose-file/merge/).
 * GitLab CI reads `!reference` as the value of another job
 * (https://docs.gitlab.com/ci/yaml/yaml_optimization/#reference-tags).
 */
const YAML_TAGS = new Set(['!reset', '!override', '!reference']);

/**
 * Whether a YAML warning is only an application tag that the parser does not know.
 * @param {{ code?: string, message: string }} error
 */
function knownTag(error) {
	const tag = /^Unresolved tag: (\S+)/.exec(error.message)?.[1];

	return error.code === 'TAG_RESOLVE_FAILED' && tag !== undefined && YAML_TAGS.has(tag);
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
	/** @type {Map<Code, import('./nix.mjs').NixWrapper>} */
	const wrappers = new Map();

	visit(tree, 'code', (node, index, parent) => {
		blocks.push(node);

		if (node.lang === 'nix' && index !== undefined) {
			wrappers.set(node, nixWrapper(parent?.children[index - 1]));
		}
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

		/** @type {Code[]} */
		const quadlets = [];

		for (const node of blocks) {
			const title = titleOf(node) ?? '';

			if (node.lang === 'dockerfile') await checkDockerfile(file, node, config, problems);
			else if (node.lang === 'ini' && UNIT.test(title)) {
				await checkUnit(file, node, join(directory, 'units'), problems);
			} else if (node.lang === 'ini' && QUADLET.test(title)) quadlets.push(node);
			else if (node.lang === 'ini') {
				problems.push(
					`${file}:${String(firstLine(node) - 1)}: ini: name the unit or Quadlet file with title="<name>.service" or title="<name>.container"`,
				);
			} else if (node.lang === 'nix') {
				checkNix(file, node, wrappers.get(node) ?? nixWrapper(undefined), problems);
			} else checkParse(file, node, problems);
		}

		await checkQuadlet(file, quadlets, join(directory, 'quadlet-check'), problems);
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
