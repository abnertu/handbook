#!/usr/bin/env node
// Prose linter for the zh-TW writing standard.
// Rules: /handbook/zh-tw/contributing/writing-guide/ (src/content/docs/zh-tw/contributing/writing-guide.mdx).
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { extname, join, relative } from 'node:path';
import { fileURLToPath } from 'node:url';
import { LineCounter, isScalar, parseDocument, visit } from 'yaml';
import { describeError, markdownParser } from './markdown.mjs';

const CJK = '\\u3400-\\u4dbf\\u4e00-\\u9fff\\uf900-\\ufaff';
/** @param {string | undefined} ch */
const isCjk = (ch) => ch !== undefined && new RegExp(`[${CJK}]`).test(ch);
/** @param {string | undefined} ch */
const isAlnum = (ch) => ch !== undefined && /[A-Za-z0-9]/.test(ch);
// Full-width marks that may stay full-width.
const FW_ALLOWED = '，。';
// Characters that must not appear in prose.
const FORBIDDEN =
	/[（）：；！？「」『』《》〈〉、【】〔〕～“”‘’…⋯—–\u3000\uff01-\uff0b\uff0d-\uff5e]/g;
// Half-width symbols that need a space when they touch a CJK character.
const SPACED_SYMBOLS = '-+=&@$#\\\\<>%';
// Neutral placeholder for removed HTML/JSX tags.
const NUL = '\u0000';

/**
 * Filler phrases the writing guide bans from prose. Code is exempt.
 * Keep this list and the list in writing-guide.mdx the same.
 */
export const BANNED_PHRASES = [
	'我們',
	'讓我們',
	'總之',
	'總而言之',
	'綜上所述',
	'簡而言之',
	'簡單來說',
	'值得注意的是',
	'需要注意的是',
	'值得一提',
	'眾所周知',
	'至關重要',
	'不可或缺',
	'無縫',
	'輕鬆',
	'強大',
	'深入探討',
	'一探究竟',
	'本文將',
	'本節將',
	'本頁將',
	'本章將',
	'接下來將',
	'希望這',
];
// Longest first, so "讓我們" is reported once and not again as "我們".
const BANNED_BY_LENGTH = [...BANNED_PHRASES].sort((a, b) => b.length - a.length);

/** Attribute and frontmatter keys whose values are visible text. */
const TEXT_KEYS = ['title', 'description', 'tagline', 'text', 'label'];

/**
 * Lint one line of visible prose. Returns a list of messages.
 * @param {string} raw
 * @returns {string[]}
 */
export function lintProse(raw) {
	const errors = [];
	let t = raw;

	// Inline code, autolinks and bare URLs count as one half-width word.
	// A code span ends at the next backtick run of the same length.
	t = t.replace(/(?<!`)(`+)(?!`)(.+?)(?<!`)\1(?!`)/g, 'x');
	t = t.replace(/<https?:\/\/[^>]*>/g, 'x');
	t = t.replace(/https?:\/\/[^\s)\]>"']+/g, 'x');
	// Links and images: keep [text], drop (target). Images become plain links.
	t = t.replace(/!\[/g, '[');
	t = t.replace(/\]\([^)]*\)/g, ']');
	// HTML/JSX tags are neutral.
	t = t.replace(/<\/?[A-Za-z][^>]*>/g, NUL);

	let words = t;

	for (const phrase of BANNED_BY_LENGTH) {
		if (!words.includes(phrase)) continue;
		errors.push(`filler phrase "${phrase}"`);
		words = words.split(phrase).join(NUL);
	}

	if (t.includes('佔')) errors.push('use "占" in place of "佔"');

	for (const m of t.matchAll(FORBIDDEN)) {
		errors.push(`forbidden full-width or typographic character "${m[0]}"`);
	}

	// Code points, so that a character outside the BMP counts as one character.
	const chars = Array.from(t);
	let quoteOpen = false;
	let boldOpen = false;
	const emOpen = { '*': false, _: false };

	for (let i = 0; i < chars.length; i++) {
		const c = chars[i] ?? '';
		const prev = chars[i - 1];
		const next = chars[i + 1];

		if (isCjk(c) && isAlnum(next)) errors.push(`missing space between "${c}" and "${next}"`);
		if (isAlnum(c) && isCjk(next)) errors.push(`missing space between "${c}" and "${next}"`);

		if (c === '*' && next === '*') {
			// "**" works like a bracket pair: space outside, none inside.
			const after = chars[i + 2];

			if (!boldOpen && isCjk(prev)) errors.push('missing space before "**"');
			if (!boldOpen && after === ' ') errors.push('space inside "**"');
			if (boldOpen && isCjk(after)) errors.push('missing space after "**"');
			if (boldOpen && prev === ' ') errors.push('space inside "**"');
			boldOpen = !boldOpen;
			i++;
			continue;
		}

		if ((c === '*' || c === '_') && !(isAlnum(prev) && isAlnum(next))) {
			// Single emphasis markers also take spaces outside only. Intraword "_" is not a marker.
			const open = emOpen[c];

			if (!open && isCjk(prev)) errors.push(`missing space before "${c}"`);
			if (!open && next === ' ') errors.push(`space inside "${c}"`);
			if (open && isCjk(next)) errors.push(`missing space after "${c}"`);
			if (open && prev === ' ') errors.push(`space inside "${c}"`);
			emOpen[c] = !open;
			continue;
		}

		if (c === '(' || c === '[') {
			if (isCjk(prev) || (c === '(' && isAlnum(prev))) errors.push(`missing space before "${c}"`);
			if (next === ' ') errors.push(`space inside "${c}"`);
		} else if (c === ')' || c === ']') {
			if (isCjk(next) || (c === ')' && isAlnum(next))) errors.push(`missing space after "${c}"`);
			if (prev === ' ') errors.push(`space inside "${c}"`);
		} else if (c === '"') {
			if (!quoteOpen && isCjk(prev)) errors.push('missing space before opening quote');
			if (!quoteOpen && next === ' ') errors.push('space inside quotes');
			if (quoteOpen && isCjk(next)) errors.push('missing space after closing quote');
			if (quoteOpen && prev === ' ') errors.push('space inside quotes');
			quoteOpen = !quoteOpen;
		} else if (':;?!'.includes(c)) {
			if (prev === ' ' && isCjk(chars[i - 2])) errors.push(`space before "${c}"`);
			if (isCjk(next) || (isCjk(prev) && isAlnum(next))) errors.push(`missing space after "${c}"`);
		} else if (c === '/') {
			if (prev === ' ' && next === ' ') errors.push('space around "/"');
		} else if (c === ',' || c === '.') {
			if (isCjk(prev)) errors.push(`half-width "${c}" after CJK; use "${c === ',' ? '，' : '。'}"`);
		} else if (c === '%' && prev === ' ' && /[0-9]/.test(chars[i - 2] ?? '')) {
			errors.push('space between number and "%"');
		} else if (SPACED_SYMBOLS.includes(c)) {
			if (isCjk(prev) || isCjk(next)) errors.push(`missing space between CJK and "${c}"`);
		} else if (FW_ALLOWED.includes(c)) {
			if (prev === ' ') errors.push(`space before "${c}"`);
			if (next === ' ') errors.push(`space after "${c}"`);
		}
	}

	return errors;
}

/** @param {string} line */
const isFence = (line) => /^\s*(```|~~~)/.test(line);
/** @param {string} line */
const isTableDivider = (line) => /^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$/.test(line);
/** @param {string} line */
const isBlockStart = (line) =>
	/^\s*([-*+]\s|\d+\.\s|#|>|\||<|:::|import\s|export\s)/.test(line) || isFence(line);
/** @param {string} s */
const firstChar = (s) => Array.from(s.trim())[0];
/** @param {string} s */
const lastChar = (s) => Array.from(s.trim()).at(-1);
/** @param {string | undefined} ch */
const isWide = (ch) => isCjk(ch) || (ch !== undefined && FW_ALLOWED.includes(ch));

/**
 * Lint string values of visible-text attributes, e.g. title="...".
 * @param {string} line
 * @param {(message: string) => void} report
 */
function lintAttributes(line, report) {
	const re = new RegExp(
		`\\b(${TEXT_KEYS.join('|')})=(?:"([^"]*)"|'([^']*)'|\\{["'\`]([^"'\`]*)["'\`]\\})`,
		'g',
	);

	for (const m of line.matchAll(re)) {
		for (const e of lintProse(m[2] ?? m[3] ?? m[4] ?? '')) report(`${m[1] ?? ''} attribute: ${e}`);
	}
}

/**
 * Whether a page description is one sentence: no sentence end before its last character.
 * Code spans are skipped.
 * @param {string} value
 */
function isOneSentence(value) {
	const text = value.replace(/(`+)(.+?)\1/g, 'x').trim();

	return !/[。?!]/.test(text.slice(0, -1));
}

/**
 * Lint the visible values of a frontmatter that starts on line 2 of its page.
 * @param {string} yaml
 * @returns {{line: number, message: string}[]}
 */
function lintFrontmatter(yaml) {
	/** @type {{line: number, message: string}[]} */
	const out = [];
	const lineCounter = new LineCounter();

	visit(parseDocument(yaml, { lineCounter }), {
		Pair(_, { key, value }, path) {
			if (!isScalar(key) || !isScalar(value) || !TEXT_KEYS.includes(String(key.value))) return;

			const name = String(key.value);
			const line = lineCounter.linePos(key.range?.[0] ?? 0).line + 1;
			/** @param {string} message */
			const report = (message) => out.push({ line, message: `frontmatter ${name}: ${message}` });
			const text = value.source ?? '';

			if (!text || lineCounter.linePos(value.range?.[1] ?? 0).line + 1 !== line) {
				report('keep the value on the line of the key');

				return;
			}

			for (const e of lintProse(text)) report(e);
			// The document and its top-level map are the only parents of a page description.
			if (name === 'description' && path.length === 2 && !isOneSentence(text))
				report('more than one sentence');
		},
	});

	return out;
}

/**
 * Lint a Markdown or MDX document.
 * @param {string} text
 * @returns {{line: number, message: string}[]}
 */
export function lintMarkdown(text) {
	/** @type {{line: number, message: string}[]} */
	const out = [];
	const lines = text.split(/\r?\n/);
	let i = 0;

	if (lines[0] === '---') {
		const end = lines.indexOf('---', 1);

		i = end === -1 ? lines.length : end + 1;
		out.push(...lintFrontmatter(lines.slice(1, i - 1).join('\n')));
	}

	// The marks that end the open code block and the open comment.
	let fence = '';
	let commentEnd = '';
	/** @type {string | null} */
	let prevProse = null;

	for (; i < lines.length; i++) {
		const line = lines[i] ?? '';
		const n = i + 1;
		/** @param {string} message */
		const report = (message) => out.push({ line: n, message });

		const marker = /^\s*(`{3,}|~{3,})/.exec(line)?.[1];

		if (fence) {
			// A run that is as long as the opening one, with nothing after it, closes the block.
			if (marker?.startsWith(fence) && line.trim() === marker) fence = '';
			prevProse = null;
			continue;
		}

		if (marker) {
			fence = marker;
			const title = /title=(?:"([^"]*)"|'([^']*)')/.exec(line);

			if (title)
				for (const e of lintProse(title[1] ?? title[2] ?? '')) report(`code block title: ${e}`);
			prevProse = null;
			continue;
		}

		let body = line;

		if (commentEnd) {
			const end = body.indexOf(commentEnd);

			if (end === -1) continue;
			body = body.slice(end + commentEnd.length);
			commentEnd = '';
		}

		body = body.replace(/<!--.*?-->/g, '').replace(/\{\/\*.*?\*\/\}/g, '');

		// A code span can hold the start of a comment as text.
		const open = /<!--|\{\/\*/.exec(body.replace(/(`+).+?\1/g, (span) => 'x'.repeat(span.length)));

		if (open) {
			commentEnd = open[0] === '<!--' ? '-->' : '*/}';
			body = body.slice(0, open.index);
		}

		if (body.trim() === '' || /^\s*(import|export)\s/.test(body) || isTableDivider(body)) {
			prevProse = null;
			continue;
		}

		const aside = /^\s*:::\w*(?:\[(.*)\])?\s*$/.exec(body);

		if (aside) {
			if (aside[1]) for (const e of lintProse(aside[1])) report(`aside title: ${e}`);
			prevProse = null;
			continue;
		}

		lintAttributes(body, report);
		const prose = body.replace(/^\s*(#{1,6}\s|>\s?|[-*+]\s|\d+\.\s)/, '');
		// Table cell delimiters and their padding are syntax, not prose.
		const cells = /^\s*\|/.test(prose) ? prose.replace(/\s*(?<!\\)\|\s*/g, NUL) : prose;

		for (const e of lintProse(cells)) report(e);

		// A soft line break between wide characters renders as a stray space.
		if (
			prevProse !== null &&
			!isBlockStart(body) &&
			isWide(lastChar(prevProse)) &&
			isWide(firstChar(body))
		) {
			report('paragraph continues on a new line; keep each paragraph on one line');
		}

		// Table rows and headings end a paragraph.
		prevProse = /^\s*(\||#)/.test(body) ? null : body;
	}

	return out;
}

/**
 * A node of the syntax tree, with only the fields that the block rules read.
 * @typedef {{ type: string, value?: string, children?: Block[], position?: { start: { line: number }, end: { line: number } } }} Block
 */

/**
 * Whether a reader sees nothing of the node: a comment, such as a lab directive, or an import.
 * @param {Block} node
 */
const isHidden = ({ type, value = '' }) =>
	type === 'mdxjsEsm' ||
	(/^mdx(Flow|Text)Expression$/.test(type) && /^\s*\/\*[^]*\*\/\s*$/.test(value)) ||
	(type === 'html' && /^\s*<!--[^]*-->\s*$/.test(value));

/**
 * Whether the visible text of a block ends in a colon. A code span may end in one, such as `name:`.
 * @param {Block} node
 * @returns {boolean}
 */
function endsInColon({ type, value = '', children = [] }) {
	if (type === 'text') return /:\s*$/.test(value);

	const last = children.findLast(
		(child) => !isHidden(child) && !(child.type === 'text' && child.value?.trim() === ''),
	);

	return last !== undefined && endsInColon(last);
}

/**
 * Whether a paragraph holds only an image.
 * @param {Block} paragraph
 */
const isImage = ({ children = [] }) => children.length === 1 && children[0]?.type === 'image';

/**
 * Whether a list item starts with a bold term and a colon, inside or after the bold.
 * @param {Block} item
 */
function isBoldTerm({ children = [] }) {
	const [term, rest] = children[0]?.children ?? [];

	return (
		term?.type === 'strong' &&
		(endsInColon(term) || (rest?.type === 'text' && /^\s*:/.test(rest.value ?? '')))
	);
}

/**
 * Lint the rules that need the block structure of a document.
 * @param {string} text
 * @param {boolean} [mdx]
 * @returns {{line: number, message: string}[]}
 */
export function lintBlocks(text, mdx = true) {
	/** @type {{line: number, message: string}[]} */
	const out = [];

	/**
	 * @param {Block} parent
	 * @param {Block | undefined} following the visible block after a list, for its last item
	 */
	const walk = (parent, following) => {
		const children = parent.children ?? [];

		children.forEach((node, i) => {
			const rest = children.slice(i + 1);
			const next = rest.find((other) => !isHidden(other));
			const inList = parent.type === 'list' || parent.type === 'listItem';
			const after = next ?? (inList ? following : undefined);

			if ((node.type === 'paragraph' || node.type === 'heading') && endsInColon(node)) {
				// Text continues the sentence only when it follows directly. After a hidden comment or a
				// list, the block that the colon introduces is missing.
				const isBlock =
					after !== undefined &&
					!['heading', 'listItem', 'thematicBreak'].includes(after.type) &&
					(after.type !== 'paragraph' || after === rest[0] || isImage(after));

				if (!isBlock)
					out.push({
						line: node.position?.end.line ?? 0,
						message: 'the line ends in a colon, but no block follows it',
					});
			}

			// An ordered list states a sequence, such as the sections of a lab.
			if (node.type === 'list' && !(/** @type {{ ordered?: boolean }} */ (node).ordered)) {
				/** @type {Block[]} */
				let terms = [];

				for (const item of [...(node.children ?? []), undefined]) {
					if (item && isBoldTerm(item)) {
						terms.push(item);
						continue;
					}

					if (terms.length >= 3)
						out.push({
							line: terms[0]?.position?.start.line ?? 0,
							message: `symmetric list: ${terms.length} items in a row start with a bold term and a colon`,
						});
					terms = [];
				}
			}

			walk(node, after);
		});
	};

	walk(markdownParser(mdx).parse(text), undefined);

	return out;
}

/**
 * Lint every string value of a JSON document.
 * @param {string} text
 * @returns {{line: number, message: string}[]}
 */
export function lintJson(text) {
	/** @type {{line: number, message: string}[]} */
	const out = [];

	/**
	 * @param {unknown} v
	 * @param {string} path
	 */
	const walk = (v, path) => {
		if (typeof v === 'string')
			for (const e of lintProse(v)) out.push({ line: 0, message: `${path}: ${e}` });
		else if (v && typeof v === 'object')
			for (const [k, x] of Object.entries(v)) walk(x, path ? `${path}.${k}` : k);
	};

	walk(JSON.parse(text), '');

	return out;
}

/**
 * Lint string literals that contain CJK in a JavaScript config file.
 * @param {string} text
 * @returns {{line: number, message: string}[]}
 */
export function lintConfig(text) {
	/** @type {{line: number, message: string}[]} */
	const out = [];

	text.split(/\r?\n/).forEach((line, idx) => {
		if (/^\s*\/\//.test(line)) return;

		for (const m of line.matchAll(/'([^'\\]*)'|"([^"\\]*)"/g)) {
			const s = m[1] ?? m[2] ?? '';

			if (!new RegExp(`[${CJK}]`).test(s)) continue;
			for (const e of lintProse(s)) out.push({ line: idx + 1, message: e });
		}
	});

	return out;
}

/**
 * Lint one file by its extension.
 * @param {string} path
 * @returns {{line: number, message: string}[]}
 */
export function lintFile(path) {
	const text = readFileSync(path, 'utf8');
	const ext = extname(path);

	if (ext === '.md' || ext === '.mdx')
		return [...lintMarkdown(text), ...lintBlocks(text, ext === '.mdx')].sort(
			(a, b) => a.line - b.line,
		);
	if (ext === '.json') return lintJson(text);
	if (ext === '.mjs' || ext === '.js' || ext === '.ts') return lintConfig(text);

	return [];
}

/**
 * @param {string} path
 * @returns {string[]}
 */
function collect(path) {
	if (statSync(path).isDirectory()) return readdirSync(path).flatMap((f) => collect(join(path, f)));

	return ['.md', '.mdx', '.json', '.mjs', '.js', '.ts'].includes(extname(path)) ? [path] : [];
}

const DEFAULT_TARGETS = [
	'src/content/docs/zh-tw',
	'src/content/docs/404.md',
	'src/content/i18n/zh-TW.json',
	'astro.config.mjs',
];

if (process.argv[1] === fileURLToPath(import.meta.url)) {
	const targets = process.argv.length > 2 ? process.argv.slice(2) : DEFAULT_TARGETS;
	let count = 0;

	for (const file of targets.flatMap(collect)) {
		const name = relative(process.cwd(), file);

		try {
			for (const { line, message } of lintFile(file)) {
				console.log(`${name}:${line}: ${message}`);
				count++;
			}
		} catch (error) {
			// A syntax error of one page must not hide the problems of the others.
			console.log(describeError(name, error));
			count++;
		}
	}

	if (count > 0) {
		console.error(`\n${count} prose problem(s) found.`);
		process.exit(1);
	}

	console.log('Prose lint passed.');
}
