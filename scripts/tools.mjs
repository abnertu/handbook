#!/usr/bin/env node
// Downloads the pinned linters that npm does not provide, and checks the SHA-256 of each download
// against scripts/tools.json. The binaries go to node_modules/.cache/handbook-tools/.
// Usage: node scripts/tools.mjs
import { spawnSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { existsSync } from 'node:fs';
import { chmod, mkdir, mkdtemp, readFile, rename, rm, writeFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import { ROOT } from './files.mjs';

/** @typedef {{ version: string, url: string, sha256: string, member?: string }} Tool */

const CACHE = `${ROOT}node_modules/.cache/handbook-tools/`;

/**
 * Reads scripts/tools.json, and fails on an entry without a version, URL or SHA-256.
 * @returns {Promise<Partial<Record<string, Tool>>>}
 */
async function readTools() {
	/** @type {unknown} */
	const data = JSON.parse(await readFile(`${ROOT}scripts/tools.json`, 'utf8'));
	/** @type {Partial<Record<string, Tool>>} */
	const tools = {};

	for (const [name, entry] of Object.entries(data && typeof data === 'object' ? data : {})) {
		/** @type {unknown} */
		const tool = entry;

		if (
			!tool ||
			typeof tool !== 'object' ||
			!('version' in tool && typeof tool.version === 'string') ||
			!('url' in tool && typeof tool.url === 'string') ||
			!('sha256' in tool && typeof tool.sha256 === 'string' && /^[0-9a-f]{64}$/.test(tool.sha256))
		) {
			throw new Error(`scripts/tools.json: ${name} needs a version, a URL and a SHA-256`);
		}

		const member = 'member' in tool && typeof tool.member === 'string' ? tool.member : undefined;

		tools[name] = { member, sha256: tool.sha256, url: tool.url, version: tool.version };
	}

	return tools;
}

/** @type {Map<string, Promise<string>>} */
const installs = new Map();

/**
 * Returns the path of a pinned tool, and downloads it first when the cache does not have it.
 * Parallel jobs share one download.
 * @param {string} name
 * @returns {Promise<string>}
 */
export function toolPath(name) {
	const path = installs.get(name) ?? install(name);

	installs.set(name, path);

	return path;
}

/**
 * @param {string} name
 * @returns {Promise<string>}
 */
async function install(name) {
	// Read on the first call of each tool, so that a bad entry fails the check that needs the tool, not the import.
	const tool = (await readTools())[name];

	if (!tool) throw new Error(`unknown tool: ${name}`);

	if (process.platform !== 'linux' || process.arch !== 'x64') {
		throw new Error(`${name}: scripts/tools.json pins only a Linux x86_64 build`);
	}

	// The SHA-256 is part of the path, so that a changed pin downloads and checks the tool again.
	const directory = `${CACHE}${name}-${tool.version}-${tool.sha256}/`;
	const binary = `${directory}${name}`;

	if (existsSync(binary)) return binary;

	const response = await fetch(tool.url);

	if (!response.ok) {
		throw new Error(`${name}: download failed with HTTP ${String(response.status)}: ${tool.url}`);
	}

	const data = Buffer.from(await response.arrayBuffer());
	const digest = createHash('sha256').update(data).digest('hex');

	if (digest !== tool.sha256) {
		throw new Error(`${name}: SHA-256 ${digest} does not match scripts/tools.json`);
	}

	// Unpack in a directory of this process, and move only the finished binary. So an interrupted
	// download leaves no binary, and another process can install the same tool at the same time.
	await mkdir(directory, { recursive: true });

	const staging = `${await mkdtemp(`${directory}partial-`)}/`;

	if (tool.member) {
		const archive = `${staging}download.tar.gz`;

		await writeFile(archive, data);

		const tar = spawnSync('tar', ['-xzf', archive, '-C', staging, tool.member], {
			encoding: 'utf8',
		});

		if (tar.status !== 0) throw new Error(`${name}: tar failed: ${tar.stderr}`);
		await rename(`${staging}${tool.member}`, `${staging}${name}`);
	} else {
		await writeFile(`${staging}${name}`, data);
	}

	await chmod(`${staging}${name}`, 0o755);
	await rename(`${staging}${name}`, binary);
	await rm(staging, { recursive: true });

	return binary;
}

/** Downloads every pinned tool that the cache does not have. */
export async function ensureTools() {
	for (const name of Object.keys(await readTools())) await toolPath(name);
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
	for (const [name, tool] of Object.entries(await readTools())) {
		const path = await toolPath(name);

		console.log(`${name} ${tool?.version ?? ''}: ${path.slice(ROOT.length)}`);
	}
}
