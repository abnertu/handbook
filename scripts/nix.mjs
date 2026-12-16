// Nix code blocks. A block is a whole Nix file or expression, unless the lab directive before it
// names a wrapper: `parse=attrs` for attributes of a set, `parse=let` for bindings of a `let`.
// `free=a,b` names the variables that the excerpt takes from the code around it. It needs `parse=`.
// Rules: /handbook/zh-tw/contributing/writing-guide/ (src/content/docs/zh-tw/contributing/writing-guide.mdx).
import { spawnSync } from 'node:child_process';

/** @typedef {import('mdast').Code} Code */
/** @typedef {{ type: string, value?: unknown }} Sibling */
/** @typedef {{ mode: string, free: string[], parse?: boolean }} NixWrapper */

/**
 * The lines before and after the block's text for each wrapper.
 * @type {Partial<Record<string, { open: string[], close: string[] }>>}
 */
const WRAPPERS = {
	expr: { close: [], open: [] },
	attrs: { close: ['}'], open: ['{'] },
	let: { close: ['in', 'null'], open: ['let'] },
};

const LAB = /^\/\*\s*lab:(?<body>.*)\*\/$/s;
const NAME = /^[A-Za-z_][\w'-]*$/;

/** nixfmt's width matches the 80 columns of the other code blocks. */
export const NIXFMT_ARGS = ['--width=80', '-'];

/**
 * The wrapper of a Nix block, from the lab directive right before it.
 * @param {Sibling | undefined} previous the node before the block in its parent
 * @returns {NixWrapper}
 */
export function nixWrapper(previous) {
	const value = previous?.type === 'mdxFlowExpression' ? previous.value : undefined;
	const body = typeof value === 'string' ? LAB.exec(value.trim())?.groups?.body : undefined;

	if (body === undefined) return { free: [], mode: 'expr' };

	const parse = /(?:^|\s)parse=(\S+)/.exec(body)?.[1];
	const free = /(?:^|\s)free=(\S+)/.exec(body)?.[1]?.split(',') ?? [];

	return { free, mode: parse ?? 'expr', parse: parse !== undefined };
}

/**
 * The source that the tools read, and the count of lines before the block's text.
 * @param {string} text
 * @param {NixWrapper} wrapper
 * @param {boolean} withFree whether a function binds the free names
 */
function wrap(text, wrapper, withFree) {
	const parts = WRAPPERS[wrapper.mode];

	if (!parts) throw new Error(`unknown parse mode ${wrapper.mode}: use expr, attrs or let`);

	// A whole file declares each name it uses. Only an excerpt takes names from the code around it.
	if (wrapper.free.length && !wrapper.parse)
		throw new Error('free= needs parse=: only an excerpt takes names from the code around it');

	const bad = wrapper.free.find((name) => !NAME.test(name));

	if (bad !== undefined) throw new Error(`free=${bad} is not a Nix name`);

	const head = withFree && wrapper.free.length ? [`{ ${wrapper.free.join(', ')} }:`] : [];
	const before = [...head, ...parts.open];

	return {
		before: before.length,
		parts,
		source: `${[...before, text, ...parts.close].join('\n')}\n`,
	};
}

/**
 * The block line of a tool's `<file>:<line>:<column>` place, and the message after it.
 * @param {string} output
 * @param {RegExp} place
 * @param {number} before
 */
function located(output, place, before) {
	const match = place.exec(output);
	const line = match ? Math.max(1, Number(match[1]) - before) : 1;

	return { line, message: (output.split('\n')[0] ?? '').replace(/^error: /, '') };
}

/**
 * Checks a block with the Nix parser, which also rejects an undefined variable and an attribute
 * that is defined twice. Returns the problem, or undefined.
 * @param {string} text
 * @param {NixWrapper} wrapper
 * @returns {{ line: number, message: string } | undefined}
 */
export function nixError(text, wrapper) {
	const { before, source } = wrap(text, wrapper, true);
	const result = spawnSync('nix-instantiate', ['--parse', '-'], {
		encoding: 'utf8',
		input: source,
	});

	if (result.error) {
		throw new Error(`nix-instantiate: ${result.error.message}. Install Nix to lint nix blocks`, {
			cause: result.error,
		});
	}

	if (result.status === 0) return undefined;

	return located(result.stderr, /at «stdin»:(\d+):\d+/, before);
}

/**
 * Formats a block with nixfmt, inside its wrapper, and removes the wrapper again.
 * @param {string} nixfmt the path of the nixfmt binary
 * @param {string} text
 * @param {NixWrapper} wrapper
 * @returns {string}
 */
export function formatNix(nixfmt, text, wrapper) {
	const { before, parts, source } = wrap(text, wrapper, false);
	const result = spawnSync(nixfmt, NIXFMT_ARGS, { encoding: 'utf8', input: source });

	if (result.error) throw result.error;

	if (result.status !== 0) {
		// nixfmt prints the place, the source line under a `|` gutter, then the reason.
		const place = /^<stdin>:(\d+):\d+/m.exec(result.stderr);
		const line = place ? Math.max(1, Number(place[1]) - before) : 1;
		const reason = result.stderr
			.split('\n')
			.find((text) => text.trim() && !/^(<stdin>:|\s*\d*\s*\|)/.test(text));

		throw Object.assign(new Error(reason ?? 'nixfmt failed'), { line });
	}

	const lines = result.stdout.replace(/\n$/, '').split('\n');
	const head = lines.slice(0, parts.open.length);
	const tail = lines.slice(lines.length - parts.close.length);

	if (head.join('\n') !== parts.open.join('\n') || tail.join('\n') !== parts.close.join('\n')) {
		throw new Error(`nixfmt changed the ${wrapper.mode} wrapper`);
	}

	const body = lines.slice(parts.open.length, lines.length - parts.close.length);
	const indent = parts.open.length ? '  ' : '';

	return body
		.map((line) => (line.startsWith(indent) ? line.slice(indent.length) : line))
		.join('\n');
}
