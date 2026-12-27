// Prettier settings for repository files. Markdown and MDX use scripts/format-markdown.mjs,
// which sets the options for code blocks in pages.

/** @type {import('prettier').Config} */
export default {
	// Starlight's own settings, which wrote the existing code: tabs, single quotes, 100 columns.
	printWidth: 100,
	singleQuote: true,
	useTabs: true,
	plugins: ['@prettier/plugin-xml', 'prettier-plugin-toml', 'prettier-plugin-astro'],
	overrides: [
		{
			// npm writes package.json with two spaces, and YAML does not allow tabs.
			files: ['*.json', '*.toml', '*.yml'],
			options: { tabWidth: 2, useTabs: false },
		},
		{
			// Double quotes match the YAML in pages and frontmatter, and they support escapes.
			files: '*.yml',
			options: { singleQuote: false },
		},
		{
			// The icon has no text nodes, so whitespace between elements has no meaning.
			files: '*.svg',
			options: { xmlWhitespaceSensitivity: 'ignore' },
		},
	],
};
