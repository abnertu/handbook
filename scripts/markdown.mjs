// The unified parser for Markdown and MDX that the formatter and the Markdown linter share.
import remarkDirective from 'remark-directive';
import remarkFrontmatter from 'remark-frontmatter';
import remarkGfm from 'remark-gfm';
import remarkMdx from 'remark-mdx';
import remarkParse from 'remark-parse';
import { unified } from 'unified';

/**
 * A placeholder such as <job-pod> in a shell block. A shell reads it as a redirection, so the
 * command fails, and the shell formatter moves it. Pages use a variable or a real value.
 */
export const PLACEHOLDER = /<[A-Za-z㐀-鿿][\w㐀-鿿.-]*>/g;

/**
 * Describes an error of one file as `file:line:column: reason`, or `file: message` when the error
 * has no position, such as a tool that cannot run.
 * @param {string} file
 * @param {unknown} error
 */
export function describeError(file, error) {
	if (!(error instanceof Error)) return `${file}: ${String(error)}`;

	// remark and micromark throw a VFileMessage, which holds the place of a syntax error.
	const { line, column, reason } =
		/** @type {{ line?: unknown, column?: unknown, reason?: unknown }} */ (error);

	if (typeof line === 'number') {
		const where = typeof column === 'number' ? `${String(line)}:${String(column)}` : String(line);

		return `${file}:${where}: ${typeof reason === 'string' ? reason : error.message}`;
	}

	// The formatter's own errors start with the file and the page line already.
	if (error.message.startsWith(`${file}:`)) return error.message;

	// micromark's MDX errors carry the place only in the text, as `reason (line:column-line:column)`.
	const placed = /^(.*) \((\d+):(\d+)(?:-\d+:\d+)?\)$/.exec(error.message);

	if (placed) return `${file}:${placed[2] ?? ''}:${placed[3] ?? ''}: ${placed[1] ?? ''}`;

	return `${file}: ${error.message}`;
}

/**
 * Starlight's syntax: YAML frontmatter, GFM, `:::note[...]` directives, and MDX for `.mdx` files.
 * @param {boolean} mdx
 */
export function markdownParser(mdx) {
	const result = unified()
		.use(remarkParse)
		.use(remarkFrontmatter, ['yaml'])
		// Aligned columns move every row when one CJK cell changes.
		.use(remarkGfm, { tablePipeAlign: false })
		.use(remarkDirective);

	if (mdx) result.use(remarkMdx);

	return result;
}
