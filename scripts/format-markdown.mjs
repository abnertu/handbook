// Formats Markdown and MDX with unified, and the code blocks and frontmatter in them with Prettier.
// Rules: /handbook/zh-tw/contributing/writing-guide/ (src/content/docs/zh-tw/contributing/writing-guide.mdx).
import pluginXml from '@prettier/plugin-xml';
import * as prettier from 'prettier';
import * as pluginSh from 'prettier-plugin-sh';
import pluginToml from 'prettier-plugin-toml';
import remarkStringify from 'remark-stringify';
import { visit } from 'unist-util-visit';
import { markdownParser, PLACEHOLDER } from './markdown.mjs';
import { formatNix, nixWrapper } from './nix.mjs';
import { toolPath } from './tools.mjs';
import { xmlError } from './xml.mjs';

/** @typedef {import('mdast').Code} Code */
/** @typedef {import('prettier').Options} Options */

// Readers copy this code: two spaces, and 80 columns, which fit the Starlight content column.
const BASE = { plugins: [pluginSh, pluginToml], printWidth: 80, tabWidth: 2, useTabs: false };

// shfmt's own defaults, which the Nacre repository uses too: operators end the line, and no space
// follows a redirection. prettier-plugin-sh defaults to the opposite. 1 is LangBash: the pages target
// Bash on Debian and Arch Linux.
const SH = { binaryNextLine: false, spaceRedirects: false, switchCaseIndent: true, variant: 1 };

/**
 * Prettier options for each code block language. Other languages stay as written.
 * @type {Partial<Record<string, Options>>}
 */
export const CODE_BLOCK_OPTIONS = {
	// dockerfmt reads only the indent and spaceRedirects. The other SH options apply when dockerfmt
	// cannot parse a file and the plugin formats it as a shell script.
	dockerfile: { ...BASE, ...SH, parser: 'dockerfile' },
	// The repository's own JavaScript uses single quotes.
	js: { ...BASE, parser: 'babel', singleQuote: true },
	json: { ...BASE, parser: 'json' },
	sh: { ...BASE, ...SH, parser: 'sh' },
	toml: {
		...BASE,
		parser: 'toml',
		// GitLab Runner's config.toml indents [runners.docker] under [[runners]].
		indentSubTables: true,
		indentTableKeyValuePairs: true,
		// A single-quoted TOML string is literal, so a changed quote can change the value.
		stringQuoteStyle: 'preserve',
		// TOML 1.1 allows multi-line inline tables, which a TOML 1.0 parser rejects.
		tomlVersion: 'v1.0.0',
	},
	// A block keeps the quotes and the text of the program output that it shows, such as libvirt's
	// single quotes. 'ignore' would rewrap long text content and change what the block says.
	xml: {
		...BASE,
		plugins: [pluginXml],
		parser: 'xml',
		xmlQuoteAttributes: 'preserve',
		xmlWhitespaceSensitivity: 'preserve',
	},
	yaml: { ...BASE, parser: 'yaml' },
};

/**
 * remark-stringify options. The other options keep their defaults.
 * @type {import('remark-stringify').Options}
 */
export const STRINGIFY_OPTIONS = {
	bullet: '-',
	// `_` cannot open emphasis between CJK characters without character references.
	emphasis: '*',
	fence: '`',
	fences: true,
	incrementListMarker: true,
	listItemIndent: 'one',
	rule: '-',
	strong: '*',
};

/** @param {boolean} mdx */
function processor(mdx) {
	return markdownParser(mdx).use(remarkStringify, STRINGIFY_OPTIONS);
}

/**
 * Removes the positions, so that two syntax trees compare by content. MDX expressions also keep
 * their parsed program in `data`, with offsets that shift when an escape before them goes away.
 * @param {unknown} node
 * @returns {unknown}
 */
function withoutPositions(node) {
	if (Array.isArray(node)) return node.map(withoutPositions);

	if (node && typeof node === 'object') {
		return Object.fromEntries(
			Object.entries(node)
				.filter(([key]) => key !== 'position' && key !== 'data')
				.map(([key, value]) => [key, withoutPositions(value)]),
		);
	}

	return node;
}

/**
 * @param {boolean} mdx
 * @param {string} text
 */
const syntax = (mdx, text) => JSON.stringify(withoutPositions(processor(mdx).parse(text)));

const TABLE_DELIMITER = /^[ >]*\|(?: *:?-+:? *\|)+ *$/;

/**
 * remark-gfm writes `| - |`. The prose linter and the lab tools expect `| --- |`. Only the
 * delimiter rows of tables change, not table-like lines in code blocks.
 * @param {boolean} mdx
 * @param {string} text
 */
function fixTableDelimiters(mdx, text) {
	/** @type {Set<number>} */
	const headers = new Set();

	visit(processor(mdx).parse(text), 'table', (node) => {
		if (node.position) headers.add(node.position.start.line);
	});

	// The delimiter row is the line after the header row: index n is line n + 1.
	return text
		.split('\n')
		.map((line, index) =>
			headers.has(index) && TABLE_DELIMITER.test(line) ? line.replace(/-+/g, '---') : line,
		)
		.join('\n');
}

// remark-stringify escapes more than it needs to, such as `## \[runners.docker]`. Drop each kind
// of escape when the syntax tree stays the same without it.
const ESCAPABLE = '[]*_<>#&`|~!+-.(){}:';

/**
 * @param {boolean} mdx
 * @param {string} text
 */
function dropEscapes(mdx, text) {
	const want = syntax(mdx, text);
	let out = text;

	for (const char of ESCAPABLE) {
		const escaped = `\\${char}`;

		if (!out.includes(escaped)) continue;

		const candidate = out.replaceAll(escaped, char);

		try {
			if (syntax(mdx, candidate) === want) out = candidate;
		} catch {
			// The escape is needed to parse.
		}
	}

	return out;
}

/**
 * An error of Prettier in a code block or the frontmatter, placed at its page line. Prettier counts
 * lines from the first line of the block, which is the line after `start`.
 * @param {string} path
 * @param {number} start the line of the opening fence or `---`
 * @param {string} what
 * @param {unknown} error
 */
function blockError(path, start, what, error) {
	const place = /** @type {{ loc?: { start?: { line?: number, column?: number } } }} */ (error).loc
		?.start;
	const message = error instanceof Error ? (error.message.split('\n')[0] ?? '') : String(error);
	const reason = message.replace(/ \(\d+:\d+\)$/, '');
	const where =
		place?.line === undefined
			? String(start)
			: `${String(start + place.line)}:${String(place.column ?? 1)}`;

	return new Error(`${path}:${where}: ${what}: ${reason}`, { cause: error });
}

/**
 * @param {string} path
 * @param {Code} node
 * @param {import('./nix.mjs').Sibling | undefined} previous the node before the block
 */
async function formatCode(path, node, previous) {
	const lang = node.lang;

	// nixfmt formats a Nix block inside the wrapper that its lab directive names. It stops on a block
	// that does not parse.
	if (lang === 'nix') {
		try {
			node.value = formatNix(await toolPath('nixfmt'), node.value, nixWrapper(previous));
		} catch (error) {
			const place = /** @type {{ line?: number }} */ (error).line ?? 1;
			const line = String((node.position?.start.line ?? 0) + place);
			const reason = error instanceof Error ? error.message : String(error);

			throw new Error(`${path}:${line}: nix block: ${reason}`, { cause: error });
		}

		return;
	}

	const options = lang ? CODE_BLOCK_OPTIONS[lang] : undefined;

	if (!lang || !options) return;

	if (lang === 'sh') {
		const lines = node.value.split('\n');
		const index = lines.findIndex((line) => new RegExp(PLACEHOLDER.source).test(line));

		if (index >= 0) {
			const line = String((node.position?.start.line ?? 0) + 1 + index);
			const match = new RegExp(PLACEHOLDER.source).exec(lines[index] ?? '')?.[0] ?? '';

			throw new Error(
				`${path}:${line}: sh block: placeholder ${match}: use a variable or a real value`,
			);
		}
	}

	// Prettier can drop a mismatched close tag, for example <b></c> becomes <b />. Stop before the block
	// changes.
	if (lang === 'xml') {
		const error = xmlError(node.value);

		if (error) {
			const line = String((node.position?.start.line ?? 0) + error.line);

			throw new Error(`${path}:${line}: xml block: ${error.message}`);
		}
	}

	try {
		node.value = (await prettier.format(`${node.value}\n`, options)).replace(/\n$/, '');
	} catch (error) {
		throw blockError(path, node.position?.start.line ?? 0, `${lang} block`, error);
	}
}

/**
 * Returns the formatted text of a Markdown or MDX file.
 * @param {string} path
 * @param {string} text
 * @returns {Promise<string>}
 */
export async function formatMarkdown(path, text) {
	const mdx = path.endsWith('.mdx');
	const tree = processor(mdx).parse(text);
	/** @type {Promise<void>[]} */
	const jobs = [];

	visit(tree, 'code', (node, index, parent) => {
		const previous = index === undefined ? undefined : parent?.children[index - 1];

		jobs.push(formatCode(path, node, previous));
	});

	visit(tree, 'yaml', (node) => {
		jobs.push(
			prettier.format(`${node.value}\n`, { ...BASE, parser: 'yaml' }).then(
				(value) => {
					node.value = value.replace(/\n$/, '');
				},
				(/** @type {unknown} */ error) => {
					throw blockError(path, node.position?.start.line ?? 0, 'frontmatter', error);
				},
			),
		);
	});

	await Promise.all(jobs);

	return dropEscapes(mdx, fixTableDelimiters(mdx, processor(mdx).stringify(tree)));
}
