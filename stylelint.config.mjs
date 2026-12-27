// Stylelint settings for the <style> of Astro components. Prettier owns the layout. The rules report
// CSS that a browser drops without a message.

/** @type {import('stylelint').Config} */
export default {
	customSyntax: 'postcss-html',
	rules: {
		'block-no-empty': true,
		'color-no-invalid-hex': true,
		'custom-property-no-missing-var-function': true,
		'declaration-block-no-duplicate-properties': true,
		'declaration-property-value-no-unknown': true,
		'media-feature-name-no-unknown': true,
		'property-no-unknown': true,
		'selector-type-no-unknown': true,
		'unit-no-unknown': true,
	},
};
