import { defineCollection } from 'astro:content';
import { z } from 'astro/zod';
import { docsLoader, i18nLoader } from '@astrojs/starlight/loaders';
import { docsSchema, i18nSchema } from '@astrojs/starlight/schema';

// Settings of a runnable page for the lab tool. The writing guide defines them.
const lab = z
	.object({
		env: z.string(),
		versions: z.array(z.string()).optional(),
		requires: z.array(z.string()).optional(),
	})
	.strict()
	.optional();

export const collections = {
	docs: defineCollection({
		loader: docsLoader(),
		schema: docsSchema({ extend: z.object({ lab }) }),
	}),
	i18n: defineCollection({ loader: i18nLoader(), schema: i18nSchema() }),
};
