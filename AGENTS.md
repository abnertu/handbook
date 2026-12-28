# AGENTS Instructions

## Secrets

- Never read or print access tokens, Runner tokens, ID tokens, passwords or private keys. The lab tool handles all of them.
- Keep them out of Git, command arguments, logs and error messages.
- Use synthetic values in tests and fixtures.

## Site

- Keep all content under `src/content/docs/zh-tw/`. Give a new language its own locale directory, so that no existing URL moves.
- Keep `src/content/docs/404.md` at the docs root. Starlight looks up the `404` entry there for the localized 404 page.
- Keep smart punctuation off. It turns half-width quotes and dashes into typographic characters that the writing guide forbids.
- After a Starlight upgrade, search its `dist/translations/zh-TW.js` and `en.js` for forbidden punctuation. Override each match in `src/content/i18n/zh-TW.json`.
- Start the dev server in background mode with `astro dev --background`. Manage it with `astro dev stop`, `astro dev status` and `astro dev logs`.
- Add a new handbook to the sidebar, the home page and the README only when its content is complete. These lists then never show an unfinished handbook.

## Labs

- Run each command of a page in `guides/` or `labs/` in a disposable environment before you publish it. The expected output comes from that run. The writing guide lists the exceptions.
- Run a page with `tools/lab/run-page.py`.
- Never commit the state of the lab tool, such as transcripts, images and keys. A transcript holds output of the host that ran it.
- When you change a rule that the lab tool applies, change the writing guide and `tools/lab/test-lab.sh` in the same commit.
- Keep large lab files, such as VM images, in `/var/tmp`. A checkout that a Nix `path:` reference copies must stay small, and `/tmp` can be in memory.

## Git

- Write commits in [Conventional Commits 1.0.0](https://www.conventionalcommits.org/en/v1.0.0/) format.
- Start the type, the scope and the description in lowercase. Keep the case of code identifiers and proper nouns.
- For a non-trivial change, write a commit body that explains why.
- Mark a breaking change with `!` and a `BREAKING CHANGE:` footer.
- Author commits as the user alone. Add no agent trailers or links, such as `Co-Authored-By` or a session URL.
- Commit as the plan progresses.
- Before you push, squash related commits into one commit to keep the history clean.
- Push only after the user approves that push. A push is public and starts pipelines.
- Keep one commit for each plan step. Each push deploys the site, and a step commit is easy to trace and revert.

## Tests

- Add a test to the repo only when it guards behavior that no existing test covers.
- The test must fail when that behavior breaks. Weigh this before you add each test. A test that cannot fail hides the break that it claims to guard.
- Run throwaway tests freely to check your work.
- Keep throwaway tests out of the repo unless they meet the bar above.
- When you change a prose linter rule, change the writing guide and the linter tests in the same commit.

## Validation

- Load the `code-quality` skill before you change code.
- After each change, run `npm run format`, `npm test`, `npm run lint` and `npm run build`.
- After a change in `tools/lab/`, also run `systemd-run --user --scope -p MemoryMax=8G tools/lab/test-lab.sh`.
- Give each new code or markup language a formatter and a linter. `npm run lint` fails on a file or a code block language that has none.

## CI

- Keep a CI check only when it catches a concrete failure that no existing check covers.
- Identify that failure before you add or keep the check.
- Apply the test rules to CI checks too.
- Run the repo's entry points against real inputs or isolated fixtures.
- Reject duplicate checks, source-text assertions, copied inventories and checks that only prove that a command or file exists. Such a check adds run time and catches no failure.
- Propagate command failures.
- Count a missing prerequisite or skipped required coverage as a failure. A skipped check otherwise reports success.
- After you change these rules, audit the repo against them.
- Validate changes locally. Then verify the required CI on the pushed commit. The CI environment differs from the local one.
- Set a time limit for each job, such as `timeout-minutes` or `timeout`. A hung job otherwise holds a runner until the host limit.
- Report each uncovered contract and each unavailable check.
- Name CI files in kebab-case by purpose, such as `deploy-production.yml`.
- Keep reserved host filenames, including `.gitlab-ci.yml`.
- Name workflows in Title Case, such as `Deploy Production`.
- Keep the repository name out of workflow names.
- Name the workflow that validates the whole repository by its action alone, such as `Validate`.
- Name job IDs in snake_case, such as `build_image`.
- Preserve proper nouns and code identifiers when applying case.
- Prefer a specific purpose, such as `deploy-production.yml`, over a vague name, such as `production.yml`.
- Omit redundant host or artifact words, as in `github-action-build.yml` and `build-workflow.yml`.
- Name each workflow, job and step by its target and action.
- Keep job display names unique within the repository. Required checks select a job by its name.
- Update dispatch references, dependencies, release gates, required check contexts and badges together when renaming CI artifacts.
- Run the checks in a workflow on `pull_request` and on `push` to branches.
- In a workflow with a `paths` filter, include each local action and each reusable workflow that the workflow uses. A change to one of them then starts the workflow.
- Start each GitHub step name with a verb, such as `Install Dependencies` or `Run Tests`.
- The site has no release workflow. Each push to `main` deploys the site.
- Keep `Validate` reusable through `workflow_call`. `Deploy Pages` calls it and deploys only after it passes.
- Keep the Node.js major version in `.nvmrc` and the `node-version` input of `withastro/action` the same. Change both in one commit.

## Docs

- Keep each doc concise and plain. Each sentence must carry information.
- Write only standing rules in `AGENTS.md`. A standing rule changes how an agent does later, unrelated tasks.
- Record a fact about one place or one failure at its source: a code comment, a test, a commit body, an ADR or an issue.
- Generate a reference for options, commands and an API from the code. Write Markdown by hand only for content that no declaration holds. A hand-copied table goes stale.
- Give the reason of a rule in the same list item, when an agent cannot derive it. The reason decides the cases that the rule does not name.
- Write English docs in US English, to the [ASD-STE100](https://www.asd-ste100.org/) writing rules:
  - Give one instruction in each sentence.
  - Write instructions in the imperative and in the active voice.
  - Use one word for one meaning, and one meaning for one word.
  - An instruction has 20 words or fewer. A description has 25 words or fewer.
- Review each sentence over these limits. Split it if it holds more than one instruction or fact.
- Use a numbered list for three or more instructions in a fixed order, also across sentences.
- Write a set of full-sentence items, or of more than five items, as a bullet list. Otherwise, the set can stay in one sentence, even when the sentence is over the limits.
- Write a non-English doc in two passes:
  1. Write an English draft to these rules.
  2. Translate the draft:
     1. Keep its sentence boundaries and one term for each concept.
     2. Keep commands, paths and code unchanged.
     3. Use the natural word order of the target language.
- Write site pages under `src/content/docs/zh-tw/` and `src/content/docs/404.md` directly in Traditional Chinese, to the writing guide.
- The two-pass rule applies to the other non-English docs.
- Read `src/content/docs/zh-tw/contributing/writing-guide.mdx` before you write or edit a page.
- Read `src/content/docs/zh-tw/contributing/structure.mdx` before you add a handbook, a section or a language.
- Read `tools/lab/README.md` before you run or change the lab tool.
