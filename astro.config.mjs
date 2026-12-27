// @ts-check
import { defineConfig } from 'astro/config';
import { satteri } from '@astrojs/markdown-satteri';
import starlight from '@astrojs/starlight';
import starlightLinksValidator from 'starlight-links-validator';

export default defineConfig({
	site: 'https://abnertu.github.io',
	base: '/handbook',
	trailingSlash: 'always',
	// No root locale: send the site root to the default locale.
	redirects: { '/': '/handbook/zh-tw/' },
	markdown: {
		// Smart punctuation turns half-width quotes and dashes into typographic ones,
		// which the writing guide forbids.
		processor: satteri({ features: { smartPunctuation: false } }),
	},
	integrations: [
		starlight({
			title: 'AbnerTu Handbook',
			defaultLocale: 'zh-tw',
			locales: {
				'zh-tw': { label: '繁體中文', lang: 'zh-TW' },
			},
			social: [{ icon: 'github', label: 'GitHub', href: 'https://github.com/abnertu/handbook' }],
			components: { Footer: './src/components/Footer.astro' },
			plugins: [starlightLinksValidator()],
			sidebar: [
				{
					label: 'CI 持續整合',
					items: [
						{
							label: 'CI 設定: GitLab CI 與 GitHub Actions',
							collapsed: true,
							items: [
								{ slug: 'ci/pipeline-config' },
								{
									label: '概念',
									items: [{ autogenerate: { directory: 'ci/pipeline-config/concepts' } }],
								},
								{
									label: '操作指南',
									items: [{ autogenerate: { directory: 'ci/pipeline-config/guides' } }],
								},
								{
									label: '參考',
									items: [{ autogenerate: { directory: 'ci/pipeline-config/reference' } }],
								},
								{
									label: '實作練習',
									items: [{ autogenerate: { directory: 'ci/pipeline-config/labs' } }],
								},
							],
						},
						{
							label: 'GitLab Runner 與 Executor',
							collapsed: true,
							items: [
								{ slug: 'ci/gitlab-runner' },
								{
									label: '概念',
									items: [{ autogenerate: { directory: 'ci/gitlab-runner/concepts' } }],
								},
								{
									label: '操作指南',
									items: [{ autogenerate: { directory: 'ci/gitlab-runner/guides' } }],
								},
								{
									label: 'Executor',
									items: [{ autogenerate: { directory: 'ci/gitlab-runner/executors' } }],
								},
								{
									label: '參考',
									items: [{ autogenerate: { directory: 'ci/gitlab-runner/reference' } }],
								},
								{
									label: '實作練習',
									items: [{ autogenerate: { directory: 'ci/gitlab-runner/labs' } }],
								},
							],
						},
					],
				},
				{
					label: '容器',
					items: [
						{
							label: '容器引擎: Docker 與 Podman',
							collapsed: true,
							items: [
								{ slug: 'containers/engines' },
								{
									label: '概念',
									items: [{ autogenerate: { directory: 'containers/engines/concepts' } }],
								},
								{
									label: '操作指南',
									items: [{ autogenerate: { directory: 'containers/engines/guides' } }],
								},
								{
									label: '參考',
									items: [{ autogenerate: { directory: 'containers/engines/reference' } }],
								},
								{
									label: '實作練習',
									items: [{ autogenerate: { directory: 'containers/engines/labs' } }],
								},
							],
						},
						{
							label: 'Compose: 多容器應用',
							collapsed: true,
							items: [
								{ slug: 'containers/compose' },
								{
									label: '概念',
									items: [{ autogenerate: { directory: 'containers/compose/concepts' } }],
								},
								{
									label: '操作指南',
									items: [{ autogenerate: { directory: 'containers/compose/guides' } }],
								},
								{
									label: '參考',
									items: [{ autogenerate: { directory: 'containers/compose/reference' } }],
								},
								{
									label: '實作練習',
									items: [{ autogenerate: { directory: 'containers/compose/labs' } }],
								},
							],
						},
					],
				},
				{
					label: '虛擬化',
					items: [
						{
							label: 'QEMU 與 KVM: 虛擬機器',
							collapsed: true,
							items: [
								{ slug: 'virtualization/qemu-kvm' },
								{
									label: '概念',
									items: [{ autogenerate: { directory: 'virtualization/qemu-kvm/concepts' } }],
								},
								{
									label: '操作指南',
									items: [{ autogenerate: { directory: 'virtualization/qemu-kvm/guides' } }],
								},
								{
									label: '參考',
									items: [{ autogenerate: { directory: 'virtualization/qemu-kvm/reference' } }],
								},
								{
									label: '實作練習',
									items: [{ autogenerate: { directory: 'virtualization/qemu-kvm/labs' } }],
								},
							],
						},
					],
				},
				{
					label: 'Nix',
					items: [
						{
							label: 'Nix 基礎',
							collapsed: true,
							items: [
								{ slug: 'nix/basics' },
								{
									label: '概念',
									items: [{ autogenerate: { directory: 'nix/basics/concepts' } }],
								},
								{
									label: '操作指南',
									items: [{ autogenerate: { directory: 'nix/basics/guides' } }],
								},
								{
									label: '參考',
									items: [{ autogenerate: { directory: 'nix/basics/reference' } }],
								},
								{
									label: '實作練習',
									items: [{ autogenerate: { directory: 'nix/basics/labs' } }],
								},
							],
						},
						{
							label: 'Nix 進階',
							collapsed: true,
							items: [
								{ slug: 'nix/advanced' },
								{
									label: '概念',
									items: [{ autogenerate: { directory: 'nix/advanced/concepts' } }],
								},
								{
									label: '操作指南',
									items: [{ autogenerate: { directory: 'nix/advanced/guides' } }],
								},
								{
									label: '參考',
									items: [{ autogenerate: { directory: 'nix/advanced/reference' } }],
								},
								{
									label: '實作練習',
									items: [{ autogenerate: { directory: 'nix/advanced/labs' } }],
								},
							],
						},
					],
				},
				{
					label: '貢獻指南',
					items: [{ autogenerate: { directory: 'contributing' } }],
				},
			],
		}),
	],
});
