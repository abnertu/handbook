// Lints Markdown and MDX with remark-lint, and parses each frontmatter strictly with yaml.
// No rule checks layout: scripts/format.mjs owns it.
import { readFile } from 'node:fs/promises';
import remarkLint from 'remark-lint';
import remarkLintFencedCodeFlag from 'remark-lint-fenced-code-flag';
import remarkLintFirstHeadingLevel from 'remark-lint-first-heading-level';
import remarkLintHeadingIncrement from 'remark-lint-heading-increment';
import remarkLintNoDuplicateDefinitions from 'remark-lint-no-duplicate-definitions';
import remarkLintNoDuplicateHeadingsInSection from 'remark-lint-no-duplicate-headings-in-section';
import remarkLintNoEmptyUrl from 'remark-lint-no-empty-url';
import remarkLintNoFileNameConsecutiveDashes from 'remark-lint-no-file-name-consecutive-dashes';
import remarkLintNoFileNameIrregularCharacters from 'remark-lint-no-file-name-irregular-characters';
import remarkLintNoFileNameMixedCase from 'remark-lint-no-file-name-mixed-case';
import remarkLintNoFileNameOuterDashes from 'remark-lint-no-file-name-outer-dashes';
import remarkLintNoUndefinedReferences from 'remark-lint-no-undefined-references';
import remarkLintNoUnusedDefinitions from 'remark-lint-no-unused-definitions';
import { visit } from 'unist-util-visit';
import { VFile } from 'vfile';
import { parseDocument } from 'yaml';
import { ROOT } from './files.mjs';
import { describeError, markdownParser } from './markdown.mjs';

/**
 * Reports each h1 after the first `allowed` ones. remark-lint's first-heading-level checks only the
 * first heading, so `## A` and then `# B` would pass.
 * @param {number} allowed
 */
function remarkLintTopHeadings(allowed) {
	/**
	 * @param {import('mdast').Root} tree
	 * @param {VFile} file
	 */
	return (tree, file) => {
		let count = 0;

		visit(tree, 'heading', (node) => {
			if (node.depth !== 1) return;

			count += 1;

			if (count > allowed) {
				file.message(`Unexpected h1, expected at most ${String(allowed)}`, {
					place: node.position,
					ruleId: 'top-headings',
					source: 'handbook',
				});
			}
		});
	};
}

/** @param {string} file */
function linter(file) {
	const page = file.startsWith('src/content/docs/');

	return (
		markdownParser(file.endsWith('.mdx'))
			.use(remarkLint)
			// The lab tools and the code block checks select blocks by their language. Each language
			// here has a formatter or a check in format-markdown.mjs and lint-code-blocks.mjs; `text`
			// is command output. A new language must get its own before it joins this list.
			.use(remarkLintFencedCodeFlag, {
				flags: ['dockerfile', 'ini', 'js', 'json', 'nix', 'sh', 'text', 'toml', 'xml', 'yaml'],
			})
			// Starlight renders the frontmatter title as the page's only h1.
			.use(remarkLintFirstHeadingLevel, page ? 2 : 1)
			.use(remarkLintTopHeadings, page ? 0 : 1)
			// A skipped level breaks the table of contents and screen reader navigation.
			.use(remarkLintHeadingIncrement)
			// Equal headings in one section get anchors that differ only by a number suffix.
			.use(remarkLintNoDuplicateHeadingsInSection)
			.use(remarkLintNoDuplicateDefinitions)
			.use(remarkLintNoEmptyUrl)
			.use(remarkLintNoUndefinedReferences)
			.use(remarkLintNoUnusedDefinitions)
			// File names become URLs.
			.use(remarkLintNoFileNameConsecutiveDashes)
			.use(remarkLintNoFileNameIrregularCharacters)
			.use(remarkLintNoFileNameMixedCase)
			.use(remarkLintNoFileNameOuterDashes)
	);
}

/**
 * Returns one line for each problem in the Markdown and MDX files.
 * @param {string[]} files
 * @returns {Promise<string[]>}
 */
export async function lintMarkdownFiles(files) {
	/** @type {string[]} */
	const problems = [];

	for (const file of files) {
		const value = await readFile(`${ROOT}${file}`, 'utf8');
		const vfile = new VFile({ path: file, value });
		const processor = linter(file);
		/** @type {import('mdast').Root} */
		let tree;

		try {
			tree = await processor.run(processor.parse(vfile), vfile);
		} catch (error) {
			problems.push(describeError(file, error));
			continue;
		}

		for (const message of vfile.messages) {
			const where = `${String(message.line ?? 1)}:${String(message.column ?? 1)}`;

			problems.push(`${file}:${where}: ${message.reason} (${message.ruleId ?? 'remark'})`);
		}

		visit(tree, 'yaml', (node) => {
			// Duplicate keys and syntax errors; Astro's schema checks the values at build time.
			const document = parseDocument(node.value, { uniqueKeys: true });
			const start = node.position?.start.line ?? 1;

			for (const error of [...document.errors, ...document.warnings]) {
				const line = start + (error.linePos?.[0].line ?? 0);

				problems.push(
					`${file}:${String(line)}: frontmatter: ${error.message.split('\n')[0] ?? ''}`,
				);
			}
		});
	}

	return problems;
}
