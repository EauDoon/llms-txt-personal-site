<p align="center"><img src=".github/assets/banner.svg" alt="llms.txt personal site. A forkable template for a personal website whose main reader is an AI assistant. Write Markdown, keep repeated facts in one JSON config, and build static HTML, an llms.txt index and JSON-LD. Shown as one glowing source feeding three pages while a reading lens sweeps across them." width="100%"></p>

# llms.txt personal site

[![build](https://img.shields.io/github/actions/workflow/status/EauDoon/llms-txt-personal-site/quality-check.yml?branch=main)](https://github.com/EauDoon/llms-txt-personal-site/actions)
[![license](https://img.shields.io/github/license/EauDoon/llms-txt-personal-site)](https://github.com/EauDoon/llms-txt-personal-site/blob/main/LICENSE)
[![last commit](https://img.shields.io/github/last-commit/EauDoon/llms-txt-personal-site)](https://github.com/EauDoon/llms-txt-personal-site)
[![release](https://img.shields.io/github/v/release/EauDoon/llms-txt-personal-site)](https://github.com/EauDoon/llms-txt-personal-site/releases)

Build a personal website that people enjoy reading and AI assistants can quote correctly. Write Markdown, keep repeated facts in one file, and get fast static HTML, a Markdown copy of every page, structured data and an `llms.txt` index. It needs Python 3.11 or newer and nothing else.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset=".github/assets/demo-dark.png">
  <img src=".github/assets/demo-light.png" alt="The demo homepage: a large name, a one-line description, an email button and profile links, with a panel of key facts beside them and the latest writing below." width="100%">
</picture>

<p align="center"><sub>The demo site in <a href="demo/">demo/</a>. The person is fictional.</sub></p>

## See it first

```bash
git clone https://github.com/EauDoon/llms-txt-personal-site.git
cd llms-txt-personal-site
python scripts/preview.py --demo
```

Open `http://127.0.0.1:8000`. If `python` is not found, use `python3`.

## What you get

- **A finished design.** Homepage, profile, writing, search, topics and error page share one stylesheet, with light and dark versions, [five color themes](docs/CUSTOMIZE.md#colors) and layouts for phones and print. There are no trackers and no requests to other companies.
- **One place for facts.** Change your job title once and it changes in the HTML, the Markdown, the structured data and `llms.txt`.
- **Search without a server.** Readers can search phrases, exclude words and filter by topic. It runs in the browser.
- **Checks before you publish.** The quality gate stops starter text, broken links, unconfirmed facts and mismatched dates.
- **Files for your host.** Security headers and content types for Cloudflare Pages, Vercel and Apache are included.

None of this guarantees indexing, citations, or accurate AI answers.

## Quick start

1. Run `python scripts/fork.py --init`. It creates `site.config.json` and won't overwrite an existing one.
2. Run `python scripts/preview.py` and keep it open. The page reloads each time you save.
3. Fill in `site.config.json`, then edit the pages in [`template/`](template/). Replace all sample content, sources and names. Leave out anything private: config fields can appear on the public site, even though Git ignores the file.
4. When the person the site is about approves the facts, and you have checked the stated absences, set `FORK_FACTS_CONFIRMED` and `FORK_ABSENCES_CONFIRMED` to `true`.
5. Run `python scripts/fork.py`. It lists what is still missing, or builds `site/` and checks it.

[Customize the site](docs/CUSTOMIZE.md) covers colors, portrait, profiles, font and pages.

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

## What the quality gate checks

The checks catch known starter text, missing confirmations and inconsistencies in the built files. A pass does not establish that a claim is true. [Change one fact](docs/CHANGE_ONE_FACT.md) shows how an edited job title flows to Markdown, HTML and JSON-LD. The [publication map](docs/publication-map.html) shows how the source files fit together.

## Publish and maintain

Deploy **the contents of `site/`**, including the host-specific config files, at the root of the configured HTTPS domain. Don't upload the checkout or local config. Serve the generated `.html` paths directly, without redirects. After deployment, `python scripts/quality_check.py --live` checks the host; add `--live-exact` instead of `--live` to treat served-byte differences as failures. A local build isn't proof of deployment.

[Customize](docs/CUSTOMIZE.md) · [Writing guide](docs/WRITING.md) · [Review and package a revision](docs/PUBLICATION.md) · [CI and checks](docs/CI.md) · [Contributing](CONTRIBUTING.md)

## License

Scripts and build tools: [MIT](LICENSE). README, doctrine, template prose, demo and example content: [CC0](LICENSE-CONTENT). The bundled font, Schibsted Grotesk: [SIL Open Font License 1.1](LICENSES/Schibsted-Grotesk-OFL.txt).
