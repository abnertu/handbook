// Checks that XML is well-formed. Prettier's XML parser accepts a close tag that does not match its
// open tag, and formatting can then drop the mismatch, so the format check cannot be the XML linter.
import { SaxesParser } from 'saxes';

/**
 * Returns the first well-formedness error of an XML document, with its line counted from 1. Like the
 * other parsers, it reports one error, because the errors after it often follow from it.
 * @param {string} text
 * @returns {{ line: number, message: string } | undefined}
 */
export function xmlError(text) {
	const parser = new SaxesParser();
	/** @type {{ line: number, message: string } | undefined} */
	let first;

	parser.on('error', (error) => {
		// saxes starts each message with the line and the column.
		first ??= { line: parser.line, message: error.message.replace(/^\d+:\d+: /, '') };
	});
	parser.write(text).close();

	return first;
}
