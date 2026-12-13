#!/usr/bin/env node
// Formats every repository file. With --check, lists unformatted files and exits 1.
// Prettier formats the files that .prettierignore does not list. Markdown and MDX use
// scripts/format-markdown.mjs. A file with no formatter fails.
import { readFile, writeFile } from 'node:fs/promises';
import * as prettier from 'prettier';
import { ROOT, repoFiles } from './files.mjs';
import { formatMarkdown } from './format-markdown.mjs';

const check = process.argv.includes('--check');
const ignorePath = `${ROOT}.prettierignore`;
const problems = [];
let count = 0;

async function format(file, text) {
	if (/\.mdx?$/.test(file)) return formatMarkdown(file, text);

	const path = `${ROOT}${file}`;
	const info = await prettier.getFileInfo(path, { ignorePath, resolveConfig: true });
	if (info.ignored) return undefined;

	if (!info.inferredParser) {
		throw new Error(`${file}: no formatter. Add one, or list the file in .prettierignore`);
	}

	const options = await prettier.resolveConfig(path);

	return prettier.format(text, { ...options, filepath: path });
}

for (const file of repoFiles()) {
	const text = await readFile(`${ROOT}${file}`, 'utf8');
	let out;

	try {
		out = await format(file, text);
	} catch (error) {
		problems.push(String(error.message));
		continue;
	}

	if (out === undefined) continue;

	count += 1;
	if (out === text) continue;

	if (check) {
		problems.push(`${file}: not formatted. Run npm run format`);
	} else {
		await writeFile(`${ROOT}${file}`, out);
		console.log(`formatted ${file}`);
	}
}

for (const problem of problems) console.error(problem);
console.log(`format: ${count} files, ${problems.length} problems`);
process.exitCode = problems.length ? 1 : 0;
