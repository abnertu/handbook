// Formats Markdown and MDX with unified, and the code blocks and frontmatter in them with Prettier.
// Rules: /handbook/zh-tw/contributing/writing-guide/ (src/content/docs/zh-tw/contributing/writing-guide.mdx).
import * as prettier from 'prettier';
import * as pluginSh from 'prettier-plugin-sh';
import pluginToml from 'prettier-plugin-toml';
import remarkDirective from 'remark-directive';
import remarkFrontmatter from 'remark-frontmatter';
import remarkGfm from 'remark-gfm';
import remarkMdx from 'remark-mdx';
import remarkParse from 'remark-parse';
import remarkStringify from 'remark-stringify';
import { unified } from 'unified';
import { visit } from 'unist-util-visit';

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
	yaml: { ...BASE, parser: 'yaml' },
};

/** @type {Partial<Record<string, string>>} */
const ALIASES = { bash: 'sh', yml: 'yaml' };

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
	const result = unified()
		.use(remarkParse)
		.use(remarkFrontmatter, ['yaml'])
		// Aligned columns move every row when one CJK cell changes.
		.use(remarkGfm, { tablePipeAlign: false })
		.use(remarkDirective);

	if (mdx) result.use(remarkMdx);

	return result.use(remarkStringify, STRINGIFY_OPTIONS);
}

/**
 * Removes the position data, so that two syntax trees compare by content.
 * @param {unknown} node
 * @returns {unknown}
 */
function withoutPositions(node) {
	if (Array.isArray(node)) return node.map(withoutPositions);

	if (node && typeof node === 'object') {
		return Object.fromEntries(
			Object.entries(node)
				.filter(([key]) => key !== 'position')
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
 * remark-gfm writes `| - |`. The prose linter and the lab tools expect `| --- |`.
 * @param {string} text
 */
function fixTableDelimiters(text) {
	return text
		.split('\n')
		.map((line) => (TABLE_DELIMITER.test(line) ? line.replace(/-+/g, '---') : line))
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
 * @param {string} path
 * @param {Code} node
 */
async function formatCode(path, node) {
	if (!node.lang) return;

	const lang = ALIASES[node.lang] ?? node.lang;
	const options = CODE_BLOCK_OPTIONS[lang];

	if (!options) return;

	try {
		node.value = (await prettier.format(`${node.value}\n`, options)).replace(/\n$/, '');
	} catch (error) {
		const line = String(node.position?.start.line ?? '?');
		const reason = error instanceof Error ? error.message.split('\n')[0] : String(error);

		throw new Error(`${path}:${line}: ${lang} block: ${reason}`, { cause: error });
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

	visit(tree, 'code', (node) => {
		jobs.push(formatCode(path, node));
	});

	visit(tree, 'yaml', (node) => {
		jobs.push(
			prettier.format(`${node.value}\n`, { ...BASE, parser: 'yaml' }).then((value) => {
				node.value = value.replace(/\n$/, '');
			}),
		);
	});

	await Promise.all(jobs);

	return dropEscapes(mdx, fixTableDelimiters(processor(mdx).stringify(tree)));
}
