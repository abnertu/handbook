# AbnerTu Handbook

Technical handbooks in Traditional Chinese on CI, containers, Nix and virtual machines, built with Astro and Starlight.

[![Deploy Pages](https://github.com/abnertu/handbook/actions/workflows/deploy-pages.yml/badge.svg?branch=main)](https://github.com/abnertu/handbook/actions/workflows/deploy-pages.yml?query=branch%3Amain)
[![Node.js](https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fraw.githubusercontent.com%2Fabnertu%2Fhandbook%2Fmain%2Fpackage.json&query=%24.engines.node&label=Node.js&logo=nodedotjs&logoColor=white&color=5FA04E)](https://nodejs.org/)
[![Astro](https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fraw.githubusercontent.com%2Fabnertu%2Fhandbook%2Fmain%2Fpackage.json&query=%24.dependencies.astro&label=Astro&logo=astro&logoColor=white&color=BC52EE)](https://astro.build/)

[![The home page of the site, with the handbook list](docs/assets/site.png)](https://abnertu.github.io/handbook/)

The home page of the published site at <https://abnertu.github.io/handbook/>.

## What it does

- Each handbook teaches one technology: concepts, how-to guides, reference pages and labs.
- Each guide and lab states the environment that its commands ran in, or why they did not run.
- A prose linter checks the punctuation, the spacing and the banned phrases of each page.
- The build rejects a broken internal link.
- Each push to `main` runs the checks, then deploys the site to GitHub Pages.

## Handbooks

| Domain | Handbook | Start page |
| --- | --- | --- |
| CI | CI configuration: GitLab CI and GitHub Actions | <https://abnertu.github.io/handbook/zh-tw/ci/pipeline-config/> |
| CI | GitLab Runner and Executor | <https://abnertu.github.io/handbook/zh-tw/ci/gitlab-runner/> |
| Containers | Container engines: Docker and Podman | <https://abnertu.github.io/handbook/zh-tw/containers/engines/> |
| Containers | Compose: multi-container applications | <https://abnertu.github.io/handbook/zh-tw/containers/compose/> |
| Virtualization | QEMU and KVM: virtual machines | <https://abnertu.github.io/handbook/zh-tw/virtualization/qemu-kvm/> |
| Nix | Nix basics | <https://abnertu.github.io/handbook/zh-tw/nix/basics/> |
| Nix | Nix advanced | <https://abnertu.github.io/handbook/zh-tw/nix/advanced/> |

## Install

Install [Node.js](https://nodejs.org/) 24. The `.nvmrc` file pins the major version.

```sh
git clone https://github.com/abnertu/handbook.git
cd handbook
npm ci
```

## Usage

Start the local preview server:

```sh
npm run dev
```

Open <http://localhost:4321/handbook/zh-tw/> in a browser.

Format the files, then run the checks that CI runs:

```sh
npm run format
npm test
npm run lint
npm run build
```

[tools/lab/README.md](tools/lab/README.md) describes the tool that runs the commands of a page in disposable VMs.

`npm test` and `npm run lint` run on Linux x86_64 only. They need `systemd-analyze`, Podman's `quadlet`, Nix's `nix-instantiate` and `python3` with PyYAML on the host. They download the pinned ShellCheck, hadolint, actionlint, lychee, nixfmt, ruff and shfmt on first use. The linter looks for `quadlet` in `/usr/lib/podman/` and `/usr/libexec/podman/`. Set `HANDBOOK_QUADLET` to its path when Podman is installed elsewhere. `quadlet` is not pinned, so Podman versions can accept different Quadlet keys. The result in CI decides.

## Content

Pages are Markdown and MDX files under `src/content/docs/zh-tw/`. Each file path maps to a URL under `/handbook/zh-tw/`.

Read the [writing guide](https://abnertu.github.io/handbook/zh-tw/contributing/writing-guide/) before you write a page. Read the [content structure guide](https://abnertu.github.io/handbook/zh-tw/contributing/structure/) before you add a handbook or a language.

## Deployment

The `Deploy Pages` workflow builds the site with the official Astro GitHub Action. It deploys only after the checks pass.

## License

The code and the configuration are under [GPL-3.0-or-later](LICENSE). The handbook content under `src/content/` is under [CC-BY-SA-4.0](LICENSE-CONTENT).
