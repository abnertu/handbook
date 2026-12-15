// Tests for scripts/format-markdown.mjs: cases where formatting would change what a page means.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { formatMarkdown } from './format-markdown.mjs';

/**
 * Builds a page from lines.
 * @param {string[]} lines
 */
const page = (lines) => `${lines.join('\n')}\n`;

test('a placeholder in a shell block fails instead of becoming a redirection', async () => {
	const text = page(['## A', '', '```sh', 'kubectl logs <job-pod> -n gitlab-runner', '```']);

	await assert.rejects(formatMarkdown('page.mdx', text), /page\.mdx:4: .*<job-pod>/);
});

test('an escape that the syntax does not need is dropped next to an MDX expression', async () => {
	const text = page([
		'## A',
		'',
		'設定 \\[runners.docker] 表格。',
		'',
		'{/* lab: id=a */}',
		'',
		'```sh',
		'true',
		'```',
	]);

	assert.match(await formatMarkdown('page.mdx', text), /^設定 \[runners\.docker\] 表格。$/m);
});

test('a table delimiter in a text block stays as written', async () => {
	const text = page(['## A', '', '```text', '|-|-|', '```']);

	assert.equal(await formatMarkdown('page.mdx', text), text);
});

test('an XML block with a mismatched close tag fails before Prettier drops the tag', async () => {
	const text = page(['## A', '', '```xml', '<a>', '  <b></c>', '</a>', '```']);

	await assert.rejects(formatMarkdown('page.mdx', text), /^Error: page\.mdx:5: xml block: /);
});

test('a nix excerpt is formatted inside the wrapper that its lab directive names', async () => {
	const text = page(['## A', '', '{/* lab: parse=attrs */}', '', '```nix', 'a = {b = 1;};', '```']);

	assert.match(await formatMarkdown('page.mdx', text), /\n```nix\na = {\n {2}b = 1;\n};\n```\n/);
});

test('a nix block that does not parse fails at its page line', async () => {
	const text = page(['## A', '', '{/* lab: parse=attrs */}', '', '```nix', 'a = ;', '```']);

	await assert.rejects(formatMarkdown('page.mdx', text), /^Error: page\.mdx:6: nix block: /);
});

test('a code block that does not parse is reported at its page line', async () => {
	const text = page(['## A', '', '```js', 'const a = 1;', 'const = 2;', '```']);

	await assert.rejects(formatMarkdown('page.mdx', text), /^Error: page\.mdx:5:\d+: js block: /);
});
