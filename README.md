<p align="center"><img src=".github/assets/banner.svg" alt="llms.txt personal site. A forkable template for a personal website whose main reader is an AI assistant. Write Markdown, keep repeated facts in one JSON config, and build static HTML, an llms.txt index and JSON-LD. Shown as one glowing source feeding three pages while a reading lens sweeps across them." width="100%"></p>

# llms.txt personal site

[![build](https://img.shields.io/github/actions/workflow/status/EauDoon/llms-txt-personal-site/quality-check.yml?branch=main)](https://github.com/EauDoon/llms-txt-personal-site/actions)
[![license](https://img.shields.io/github/license/EauDoon/llms-txt-personal-site)](https://github.com/EauDoon/llms-txt-personal-site/blob/main/LICENSE)
[![last commit](https://img.shields.io/github/last-commit/EauDoon/llms-txt-personal-site)](https://github.com/EauDoon/llms-txt-personal-site)
[![release](https://img.shields.io/github/v/release/EauDoon/llms-txt-personal-site)](https://github.com/EauDoon/llms-txt-personal-site/releases)

Build a personal website from Markdown and one file of shared facts. Each page has readable HTML, a Markdown copy, and structured data. An `llms.txt` index points assistants to the sources. None of this guarantees indexing, citations, or accurate AI answers. [See the built example](example/).

## Quick start

**With an assistant:** copy this into the workspace where you want to prepare your site.

```text
Help me set up https://github.com/EauDoon/llms-txt-personal-site as my
personal site. First check the files, Python version and tools available here;
adapt the steps before saving anything. Use this workflow for requests to
build or update my public profile site, not for general biography questions.
If you cannot select it automatically, I'll say “update my profile site.”
Use only facts and sources I approve for public release. Show me the local
preview and any gaps; don't mark facts confirmed or publish on my behalf.
```

**By hand:** use Git and Python 3.11 or newer. No third-party Python packages are required.

1. In your own checkout, run `python scripts/fork.py --init` to create `site.config.json`. It won't overwrite an existing config.
2. Edit repeated facts in that config and prose in [`template/`](template/). Replace sample content, sources and names. Config fields can appear on the public site even though Git ignores the file. Don't include credentials or private details.
3. Only after the subject approves the facts and you check the stated absences, set `FORK_FACTS_CONFIRMED` and `FORK_ABSENCES_CONFIRMED` to `true`.
4. Run `python scripts/fork.py`. It checks the inputs, builds into `site/`, then checks the output. Review the generated pages before publication.

## What the quality gate checks

The checks catch known starter text, missing confirmations and inconsistencies in the built files. A pass does not establish that a claim is true. [Change one fact](docs/CHANGE_ONE_FACT.md) shows how an edited job title flows to Markdown, HTML and JSON-LD. The [publication map](docs/publication-map.html) shows how the source files fit together.

## Publish and maintain

Deploy **the contents of `site/`**, including the host-specific config files, at the root of the configured HTTPS domain. Don't upload the checkout or local config. Serve the generated `.html` paths directly, without redirects. After deployment, `python scripts/quality_check.py --live` checks the host; add `--live-exact` instead of `--live` to treat served-byte differences as failures. A local build isn't proof of deployment.

[Writing guide](docs/WRITING.md) · [Review and package a revision](docs/PUBLICATION.md) · [CI and checks](docs/CI.md) · [Contributing](CONTRIBUTING.md)

## License

Scripts and build tools: [MIT](LICENSE). README, doctrine, template prose and example content: [CC0](LICENSE-CONTENT).
