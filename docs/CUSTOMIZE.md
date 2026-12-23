# Customize the site

Every look and layout choice is in one of three places: `site.config.json` for the choices most people change, [`template/site.css`](../template/site.css) for the design, and [`template/index.html`](../template/index.html) for the homepage. Keep `python scripts/preview.py` running while you work. It rebuilds and reloads when you save, and it shows build errors on the page.

## Colors

Set `THEME` in the config to `spruce`, `cobalt`, `ember`, `plum` or `graphite`. Every theme has a light and a dark version, and the reader's system setting picks between them. A test measures each text and link color at 4.5:1 or better against its background.

![The demo homepage in the five themes](../.github/assets/themes.png)

For your own colors, replace the line `{{THEME_TOKENS}}` in `template/site.css` with seven properties. The first value of each pair is for light, the second for dark:

```css
--bg: light-dark(#fbfcfb, #101413);
--surface: light-dark(#eef3f0, #19201e);
--fg: light-dark(#17201d, #e7edea);
--muted: light-dark(#52605b, #a2b0ab);
--line: light-dark(#d5dfda, #2c3633);
--accent: light-dark(#0b6a4c, #7dd3ae);
--on-accent: light-dark(#ffffff, #0d1b16);
```

The icon in `template/favicon.svg` takes its color from `THEME`. Edit that file too, or replace it with your own.

## Portrait

Put a `.jpg`, `.png`, `.webp` or `.avif` file in `template/` and name it in the config:

```json
"PORTRAIT": "portrait.jpg",
"PORTRAIT_ALT": "Your Name at a workbench",
```

The homepage shows it at a 4 to 5 ratio, so use an image at least 800 by 1000 pixels and compress it first. It also becomes the image in link previews and in the structured data. Without a portrait, the key facts take its place beside your name.

## Profiles

`LINKEDIN_SLUG` and `X_HANDLE` are optional. Set either one to `""` and no page mentions it. List other profiles in `PROFILES`:

```json
"PROFILES": [
  { "label": "GitHub", "url": "https://github.com/yourhandle" },
  { "label": "ORCID", "url": "https://orcid.org/0000-0000-0000-0000" }
]
```

Each entry appears on the homepage, the profile, contact, press and question pages, and in the `sameAs` list that tells search engines which accounts are the same person. Only list accounts that are certainly yours.

## Font

The site serves Schibsted Grotesk from `template/fonts/`, so no request goes to another company. To change it, put a `.woff2` file in that folder, point the `@font-face` rule in `site.css` at it, and change `--sans`. For the reader's own system font, delete the `@font-face` rules and the first name in `--sans`. Languages outside the Latin alphabet already use the system font.

## Pages and header

Delete a Markdown page in `template/` that you don't need, then remove the links to it. The build leaves deleted pages out of the header, and the quality gate names links that still point to them. The header shows profile, writing, search and contact; change `HEADER_PAGES` in [`scripts/site_shell.py`](../scripts/site_shell.py) for another set.

`template/index.html` and `template/404.html` use these tokens. Everything else in them is plain HTML that you can move, change or delete.

| Token | What it adds |
|---|---|
| `{{HEAD_ASSETS}}` | Stylesheet and icon |
| `{{SITE_HEADER}}`, `{{SITE_HEADER_HOME}}` | Header with navigation |
| `{{SITE_FOOTER}}`, `{{SITE_FOOTER_HOME}}` | Footer with contact, review date and Markdown copy |
| `{{SOCIAL_META}}` | Link-preview image and X handle, when set |
| `{{HOME_PORTRAIT}}`, `{{HOME_PROFILE_LINKS}}` | Portrait and profile links, when set |
| `{{HOME_KEY_FACTS}}`, `{{HOME_QUESTIONS}}` | The facts and answers that the structured data also states |

The shipped Content-Security-Policy allows scripts, styles and fonts from your own domain only. A script inside a page or a file from a CDN will not load; put the file in `template/` instead.

## Language

Set `SITE_LANGUAGE` to a tag such as `de` or `pt-BR`. It marks the language of every page. Interface labels such as "Search" stay in English until you translate them in `scripts/site_shell.py` and `scripts/build_catalog.py`.

## Agent Card

A static personal site is not an A2A server. Set `A2A_AGENT_CARD_PATH` to a local JSON file only if your domain fronts a real A2A v1 endpoint. The build checks that card and publishes it at `/.well-known/agent-card.json`.

## Update a site you made earlier

A template without `site.css` still builds and keeps its own homepage. Its generated pages use a small built-in style. To move to the shared design:

1. If you wrote your own `template/site.css`, rename it and update the link in your homepage. Then copy the new `scripts/`, and add `template/site.css`, `template/favicon.svg`, `template/fonts/` and `LICENSES/`.
2. Run `python scripts/preview.py`. The generated pages and articles now use the shared design.
3. Take the new `template/index.html` and `template/404.html`, then move your own changes across.
4. In `profile.md`, `contact.md`, `faq.md` and `press.md`, replace hand-written LinkedIn and X lines with the tokens in the current template, such as `{{PROFILE_LINK_ROWS}}`. Do this before you blank `LINKEDIN_SLUG` or `X_HANDLE`. The build stops and names any page that still needs the missing value.
