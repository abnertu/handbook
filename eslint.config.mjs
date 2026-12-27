// ESLint settings. Prettier owns the layout. @stylistic adds the blank lines between blocks that
// Prettier keeps but does not add. scripts/lint.mjs passes the repository files.
import js from '@eslint/js';
import json from '@eslint/json';
import stylistic from '@stylistic/eslint-plugin';
import astro from 'eslint-plugin-astro';
import { defineConfig } from 'eslint/config';
import globals from 'globals';
import tseslint from 'typescript-eslint';

/** @type {import('eslint').Linter.RulesRecord} */
const blankLines = {
	'@stylistic/lines-between-class-members': ['error', 'always', { exceptAfterSingleLine: true }],
	'@stylistic/padding-line-between-statements': [
		'error',
		{ blankLine: 'always', prev: 'directive', next: '*' },
		{ blankLine: 'always', prev: 'import', next: '*' },
		{ blankLine: 'any', prev: 'import', next: 'import' },
		{ blankLine: 'always', prev: ['const', 'let', 'var'], next: '*' },
		{ blankLine: 'any', prev: ['const', 'let', 'var'], next: ['const', 'let', 'var'] },
		{ blankLine: 'always', prev: '*', next: 'multiline-block-like' },
		{ blankLine: 'always', prev: 'multiline-block-like', next: '*' },
		{ blankLine: 'always', prev: '*', next: 'return' },
	],
};

export default defineConfig([
	{
		// Written by npm.
		ignores: ['package-lock.json'],
	},
	{
		files: ['**/*.mjs', '**/*.ts'],
		extends: [
			js.configs.recommended,
			tseslint.configs.strictTypeChecked,
			tseslint.configs.stylisticTypeChecked,
		],
		languageOptions: {
			globals: globals.node,
			parserOptions: { projectService: true, tsconfigRootDir: import.meta.dirname },
		},
		plugins: { '@stylistic': stylistic },
		rules: {
			...blankLines,
			// node:test reports a failed test itself, so its test() promise needs no await.
			'@typescript-eslint/no-floating-promises': [
				'error',
				{
					allowForKnownSafeCalls: [
						{ from: 'package', name: ['describe', 'it', 'suite', 'test'], package: 'node:test' },
					],
				},
			],
			// A number prints the same in every locale; objects and undefined stay errors.
			'@typescript-eslint/restrict-template-expressions': ['error', { allowNumber: true }],
		},
	},
	{
		files: ['**/*.astro'],
		extends: [js.configs.recommended, astro.configs.recommended],
		plugins: { '@stylistic': stylistic },
		rules: blankLines,
	},
	{
		files: ['**/*.json'],
		ignores: ['tsconfig.json'],
		language: 'json/json',
		extends: [json.configs.recommended],
	},
	{
		// TypeScript reads tsconfig.json as JSON with comments.
		files: ['tsconfig.json'],
		language: 'json/jsonc',
		extends: [json.configs.recommended],
	},
]);
