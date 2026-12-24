#!/usr/bin/env python3
"""Build a site from template/ + site.config.json into site/.

    python scripts/build.py

Builds into a sibling staging directory in nine steps, then replaces site/:
  1. fill placeholders from site.config.json into every template file and
     publish any configured search-engine verification proofs
  2. publish an explicitly configured, validated A2A v1 Agent Card
  3. index every writing/*.md page in llms.txt
  4. generate an HTML companion for every writing/*.md page
  5. generate readable HTML companions for the core root pages
  6. generate the writing directory, topic pages, search index and Atom feed
  7. concatenate every Markdown page into llms-full.txt
  8. generate sitemap.xml from the public files that were built
  9. write content-manifest.json, the byte inventory of the output

A failure in any step leaves the previous site/ in place. Then run
scripts/quality_check.py before you deploy.
"""
import argparse
import html
import json
import os
import re
import shutil
import stat
import sys
import tempfile
from urllib.parse import quote, urlsplit

from build_sitemap import validate_last_updated, verification_files
from email_addresses import validate_email_address
import site_shell
from console_output import configure
from version import __version__

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TEMPLATE = os.path.join(ROOT, "template")
OUT = os.path.join(ROOT, "site")
CONFIG = os.path.join(ROOT, "site.config.json")
WINDOWS_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x0400)
# Copied through as bytes. Every other template file is text and can carry a
# {{PLACEHOLDER}}, including scripts and host rules that have no such suffix.
# .svg is text on purpose: it is XML and may carry a placeholder.
BINARY_SUFFIXES = (
    ".png", ".jpg", ".jpeg", ".gif", ".ico", ".webp", ".avif", ".bmp", ".pdf",
    ".woff", ".woff2", ".ttf", ".otf", ".eot",
    ".mp3", ".mp4", ".webm", ".ogg", ".wav",
    ".zip", ".gz",
)
REQUIRED_CONFIG = (
    "DOMAIN",
    "FULL_NAME",
    "GIVEN_NAME",
    "FAMILY_NAME",
    "EMAIL",
    "JOB_TITLE",
    "EMPLOYER",
    "EMPLOYER_URL",
    "EMPLOYER_DESC",
    "CITY",
    "COUNTRY_CODE",
    "COUNTRY_NAME",
    "SUMMARY",
    "ABSENCE_EMPLOYMENT_DATES",
    "ABSENCE_RECORDED_MEDIA",
    "ABSENCE_BYLINED_ARTICLE",
    "LAST_UPDATED",
)
# Optional SITE_LANGUAGE sets <html lang> and Article inLanguage on every page.
DEFAULT_SITE_LANGUAGE = "en"


class PreEscapedMarkup(str):
    """Markup the builder generated and escaped itself; fill() inserts it as is."""


def load_config(path=None):
    """Read and validate a site config, site.config.json unless path names another."""
    path = path or CONFIG
    name = os.path.basename(path)
    if not os.path.exists(path):
        sys.exit("No %s. Create site.config.json with python scripts/fork.py --init and fill it in." % name)
    try:
        # utf-8-sig also reads a file saved with a byte order mark, as
        # Windows PowerShell 5.1 and some editors write it.
        with open(path, encoding="utf-8-sig") as f:
            cfg = json.load(f)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        sys.exit("%s is not valid JSON: %s" % (name, exc))
    except OSError as exc:
        sys.exit("%s could not be read: %s" % (name, exc))
    if not isinstance(cfg, dict):
        sys.exit("%s must contain an object" % name)
    missing = [key for key in REQUIRED_CONFIG if not isinstance(cfg.get(key), str) or not cfg[key].strip()]
    if missing:
        sys.exit("%s is missing required keys: %s" % (name, ", ".join(missing)))
    domain = cfg["DOMAIN"]
    if (
        not isinstance(domain, str)
        or len(domain) > 253
        or not all(re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", label) for label in domain.split("."))
    ):
        sys.exit("DOMAIN should be a bare hostname, e.g. yourname.com (no https://)")
    try:
        validate_last_updated(cfg["LAST_UPDATED"])
        validate_public_contacts(cfg)
        validate_site_language(cfg.get("SITE_LANGUAGE", DEFAULT_SITE_LANGUAGE))
        validate_appearance(cfg)
        verification_files(cfg)
    except ValueError as exc:
        sys.exit(str(exc))
    return cfg


def validate_site_language(value):
    """Accept a BCP 47 style language tag such as en, de or pt-BR."""
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z]{2,3}(-[A-Za-z0-9]{1,8})*", value):
        raise ValueError("SITE_LANGUAGE must be a language tag such as en, de or pt-BR")
    return value


def validate_appearance(cfg):
    """Check the optional THEME, PORTRAIT and PORTRAIT_ALT keys."""
    if cfg.get("THEME"):
        site_shell.validate_theme(cfg["THEME"])
    if cfg.get("PORTRAIT"):
        site_shell.validate_portrait(cfg["PORTRAIT"])
    if not isinstance(cfg.get("PORTRAIT_ALT", ""), str):
        raise ValueError("PORTRAIT_ALT must be a string that describes the portrait")


def validate_public_contacts(cfg):
    """Reject executable URLs and ambiguous contact routes before publishing.

    LINKEDIN_SLUG and X_HANDLE are optional: an absent or empty value means
    the subject has no such profile, and no page mentions one.
    """
    validate_email_address(cfg.get("EMAIL"))
    for key, pattern, hint in (
        ("LINKEDIN_SLUG", r"[A-Za-z0-9_-]+",
         "the part of your profile address after linkedin.com/in/, such as your-name, not the full URL"),
        ("X_HANDLE", r"[A-Za-z0-9_]+", "the handle alone, such as yourhandle, without @ or a URL"),
    ):
        if cfg.get(key) in (None, ""):
            continue
        if not isinstance(cfg[key], str) or not re.fullmatch(pattern, cfg[key]):
            raise ValueError("%s must be a plain public contact identifier: %s" % (key, hint))
    site_shell.validate_profiles(cfg.get("PROFILES", []))
    urls = [("EMPLOYER_URL", cfg.get("EMPLOYER_URL"))]
    alumni = cfg.get("ALUMNI_OF", [])
    if not isinstance(alumni, list) or any(not isinstance(item, dict) for item in alumni):
        raise ValueError("ALUMNI_OF must be an array of objects")
    # Both collections are published as JSON-LD, which is read as fact: an
    # organization without a name or a null topic says nothing true.
    if any(not isinstance(item.get("name"), str) or not item["name"].strip() for item in alumni):
        raise ValueError("every ALUMNI_OF entry needs a nonempty name")
    topics = cfg.get("KNOWS_ABOUT", [])
    if isinstance(topics, str):
        topics = [topics]
    if not isinstance(topics, list) or any(
        not isinstance(topic, str) or not topic.strip() for topic in topics
    ):
        raise ValueError("KNOWS_ABOUT must be an array of nonempty strings")
    urls.extend(("ALUMNI_OF url", item.get("url")) for item in alumni)
    for key, value in urls:
        try:
            parsed = urlsplit(value) if isinstance(value, str) else None
            valid = (parsed and parsed.scheme in {"https", "http"} and parsed.hostname
                     and not parsed.username and not parsed.password and not parsed.fragment
                     and not any(c.isspace() or ord(c) < 32 or c in '\\<>"' for c in value))
            if parsed:
                parsed.port
        except ValueError:
            valid = False
        if not valid:
            raise ValueError("%s must be an absolute HTTP(S) URL without credentials or fragment" % key)


def fill(text, cfg, plain_text=False, markdown=False):
    """Replace {{KEY}} with the config value. Scalars only; lists are handled by the caller.

    User-configured values are HTML-escaped because {{KEY}} substitutions
    can land inside HTML attributes. JSON_LD is generated by json_block(),
    which serializes and script-escapes the complete document, so it must
    be inserted without HTML entity encoding. plain_text preserves the configured
    EMAIL spelling only; other substitutions retain their existing escaping.

    markdown marks a Markdown or text target such as profile.md or llms.txt.
    Nothing there is an HTML attribute, so quotation marks and apostrophes
    stay literal, as they do in the generated writing links: a reader of the
    source sees O'Brien, not O&#x27;Brien. &, < and > are still escaped, and
    the EMAIL rules do not change.
    """
    import html as _html
    def sub(m):
        key = m.group(1)
        val = cfg.get(key)
        if val is None:
            return m.group(0)          # leave unknown tokens visible rather than blanking them
        if isinstance(val, (list, dict)):
            return m.group(0)
        if isinstance(val, PreEscapedMarkup):
            return str(val)
        if key == 'EMAIL' and plain_text:
            return str(val)
        escaped = _html.escape(str(val), quote=key == 'EMAIL' or not markdown)
        if key == 'EMAIL':
            # Contact spelling is literal in both HTML and Markdown tables,
            # emphasis and code. EMAIL_URI separately carries the URI encoding.
            escaped = re.sub(r'[*_`|\[\]\\]', lambda match: '&#%d;' % ord(match[0]), escaped)
        return escaped

    def with_stop(m):
        value = sub(m)
        # "Acme Inc." already ends the sentence in "at {{EMPLOYER}}."
        return value if m.group(2) and value.endswith(".") else value + (m.group(2) or "")
    return re.sub(r"\{\{([A-Z0-9_]+)\}\}(\.(?![.\w]))?", with_stop, text)


def without_guidance(text, relative):
    """Leave the notes to the author out of the published copy.

    The HTML pages never show the comments of a Markdown page. Its Markdown
    copy and llms-full.txt are what AI assistants read, so the comments must
    not reach those files either. The metadata comment of an article stays,
    and so does a comment in a code fence or in inline code. On an HTML page only the
    template's own GUIDANCE blocks go: other comments can be markers.
    """
    relative = relative.replace("\\", "/")
    suffix = os.path.splitext(relative)[1].lower()
    if suffix == ".html":
        return re.sub(r"<!-- GUIDANCE, delete this\b.*?-->\n*", "", text, flags=re.DOTALL)
    if suffix != ".md":
        return text
    from build_writing_html import lines_without_comments, parse_front_matter
    start = 0
    if relative.startswith("writing/") and parse_front_matter(text.lstrip("\ufeff"))[0]:
        start = re.match(r"[\s\ufeff]*<!--.*?-->", text, re.DOTALL).end()
    source = text[start:].split("\n")
    visible, unclosed = lines_without_comments(text[start:], nested_fences=True)
    if unclosed:
        raise ValueError("a comment is not closed in %s; end it with -->, or use a "
                         "fenced code block to show it as code" % relative)
    # The first line of an article body is the end of its metadata line.
    kept = [visible[0]] if start else []
    removed = False
    for before, after in list(zip(source, visible, strict=True))[len(kept):]:
        if before != after and not after.strip():
            removed = True
            continue
        if removed and kept and kept[-1].strip() and after.strip():
            # The comment kept two blocks apart, so a blank line must.
            kept.append("")
        elif removed and not after.strip() and (not kept or not kept[-1].strip()):
            continue
        kept.append(after)
        removed = False
    return text[:start] + "\n".join(kept)


def json_block(cfg):
    """Generate the complete JSON-LD document with script-safe JSON encoding.

    Every statement in the graph comes from a config field that says it.
    CITY, COUNTRY_CODE and COUNTRY_NAME say where the subject is based, so
    they describe the Person's home location only. They are not a
    nationality, and they are not the employer's address: the config states
    neither, and structured data is read as fact.
    """
    domain_url = "https://%s/" % cfg["DOMAIN"]
    person_id = "%s#person" % domain_url
    faq = home_questions(cfg)
    employer_id = "%s#employer" % domain_url
    same_as = [url for _, _, url, _ in site_shell.profile_links(cfg)]
    document = {
        "@context": "https://schema.org",
        "@graph": [
            {
                "@type": "Person",
                "@id": person_id,
                "name": cfg["FULL_NAME"],
                "givenName": cfg["GIVEN_NAME"],
                "familyName": cfg["FAMILY_NAME"],
                "url": domain_url,
                "mainEntityOfPage": domain_url,
                "jobTitle": cfg["JOB_TITLE"],
                "email": cfg["EMAIL"],
                "description": cfg["SUMMARY"],
                "worksFor": {"@id": employer_id},
                "homeLocation": {
                    "@type": "Place",
                    "name": "%s, %s" % (cfg["CITY"], cfg["COUNTRY_NAME"]),
                    "address": {
                        "@type": "PostalAddress",
                        "addressLocality": cfg["CITY"],
                        "addressCountry": cfg["COUNTRY_CODE"],
                    },
                },
                "knowsAbout": cfg.get("KNOWS_ABOUT", []),
                "alumniOf": [
                    {
                        "@type": "Organization",
                        "name": alumnus.get("name", ""),
                        "sameAs": alumnus.get("url", ""),
                    }
                    for alumnus in cfg.get("ALUMNI_OF", [])
                ],
                "hasOccupation": {
                    "@type": "Occupation",
                    "name": cfg["JOB_TITLE"],
                    "occupationLocation": {"@type": "City", "name": cfg["CITY"]},
                },
                "sameAs": same_as,
                **({"image": domain_url + cfg["PORTRAIT"]} if cfg.get("PORTRAIT") else {}),
            },
            {
                "@type": "Organization",
                "@id": employer_id,
                "name": cfg["EMPLOYER"],
                "url": cfg["EMPLOYER_URL"],
                "description": cfg["EMPLOYER_DESC"],
            },
            {
                "@type": "ProfilePage",
                "@id": "%s#profilepage" % domain_url,
                "url": domain_url,
                "name": "%s: %s, %s"
                % (cfg["FULL_NAME"], cfg["JOB_TITLE"], cfg["EMPLOYER"]),
                "mainEntity": {"@id": person_id},
                "dateModified": cfg["LAST_UPDATED"],
            },
            {
                "@type": "FAQPage",
                "@id": "%s#faq" % domain_url,
                "url": domain_url,
                "mainEntity": [
                    {
                        "@type": "Question",
                        "name": question,
                        "acceptedAnswer": {"@type": "Answer", "text": answer},
                    }
                    for question, answer in faq
                ],
            },
        ],
    }
    encoded = json.dumps(document, indent=2, ensure_ascii=False)
    encoded = (
        encoded.replace("&", "\\u0026")
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )
    return {
        "JSON_LD": PreEscapedMarkup(encoded),
        # HOME_FACTS is both sections together, for a homepage written before
        # they could be placed separately.
        "HOME_FACTS": PreEscapedMarkup(home_key_facts(cfg) + "\n\n" + home_questions_html(faq)),
        "HOME_KEY_FACTS": home_key_facts(cfg),
        "HOME_QUESTIONS": home_questions_html(faq),
    }


def home_questions(cfg):
    """Return the homepage questions and answers as (question, answer) pairs.

    The FAQPage JSON-LD and the visible homepage section both read this list,
    so the structured data never states a question the page does not show.
    """
    return [
        ("Who is %s?" % cfg["FULL_NAME"], cfg["SUMMARY"]),
        ("What is %s's job title?" % cfg["FULL_NAME"],
         "%s at %s." % (cfg["JOB_TITLE"], cfg["EMPLOYER"].removesuffix("."))),
        ("How should I contact %s?" % cfg["FULL_NAME"],
         " ".join(filter(None, ("%s for business, partnerships and integrations." % cfg["EMAIL"],
                                site_shell.contact_routes(cfg))))),
    ]


def home_key_facts(cfg):
    """Render the homepage's visible copy of every fact in its JSON-LD.

    AI fetchers outside Google have been observed to drop JSON-LD and read
    only the visible text, so a fact that lives only in structured data is a
    fact most agents never see. This section and the questions below state
    each one in plain HTML.
    """
    esc = html.escape
    rows = [
        ("Role", "%s at %s" % (cfg["JOB_TITLE"], cfg["EMPLOYER"])),
        ("Based in", "%s, %s" % (cfg["CITY"], cfg["COUNTRY_NAME"])),
    ]
    if cfg.get("EMPLOYER_DESC"):
        rows.append(("About %s" % cfg["EMPLOYER"], cfg["EMPLOYER_DESC"]))
    known = cfg.get("KNOWS_ABOUT", [])
    if isinstance(known, str):
        known = [known]
    if known:
        rows.append(("Knows about", known))
    alumni = [entry.get("name", "") for entry in cfg.get("ALUMNI_OF", [])]
    if alumni:
        rows.append(("Previously", alumni))
    lines = ['<section class="facts">', "<h2>Key facts</h2>", "<dl>"]
    for term, value in rows:
        if isinstance(value, list) and len(value) > 1:
            shown = "<ul>%s</ul>" % "".join("<li>%s</li>" % esc(item) for item in value)
        else:
            shown = esc(value[0] if isinstance(value, list) else value)
        lines.append("  <div><dt>%s</dt><dd>%s</dd></div>" % (esc(term), shown))
    lines += ["</dl>", "</section>"]
    return PreEscapedMarkup("\n".join(lines))


def home_questions_html(faq):
    """Render the homepage questions that the FAQPage JSON-LD also states."""
    esc = html.escape
    lines = ['<section class="split questions">', "<h2>Common questions</h2>", "<div>"]
    for question, answer in faq:
        lines.append("<h3>%s</h3>" % esc(question))
        lines.append("<p>%s</p>" % esc(answer))
    lines += ["</div>", "</section>"]
    return PreEscapedMarkup("\n".join(lines))


def is_link_like(path):
    """Return whether path can redirect traversal outside the template tree."""
    if os.path.islink(path):
        return True
    isjunction = getattr(os.path, "isjunction", None)
    if isjunction and isjunction(path):
        return True
    attributes = getattr(os.lstat(path), "st_file_attributes", 0)
    return bool(attributes & WINDOWS_REPARSE_POINT)


def template_files(template_dir):
    """Inventory bounded, regular sources before any template bytes are read."""
    if not os.path.lexists(template_dir):
        raise OSError("template path does not exist: %s" % template_dir)
    if is_link_like(template_dir):
        raise OSError("refusing to build from link-like template root: %s" % template_dir)
    if not os.path.isdir(template_dir):
        raise OSError("template path is not a directory: %s" % template_dir)

    from build_inventory import MAX_FILES, MAX_FILE_BYTES, MAX_TOTAL_BYTES
    n, total_bytes = 0, 0
    sources = []
    def walk_error(error):
        raise error
    for dirpath, dirs, files in os.walk(template_dir, onerror=walk_error):
        for dirname in dirs:
            path = os.path.join(dirpath, dirname)
            if is_link_like(path):
                raise OSError(
                    "refusing to build from link-like template path: %s"
                    % os.path.relpath(path, template_dir)
                )
        for f in files:
            src = os.path.join(dirpath, f)
            relative = os.path.relpath(src, template_dir)
            if is_link_like(src):
                raise OSError(
                    "refusing to build from link-like template path: %s" % relative
                )
            if not os.path.isfile(src):
                raise OSError(
                    "refusing to build from non-regular template path: %s" % relative
                )
            size = os.path.getsize(src)
            total_bytes += size
            if n >= MAX_FILES or size > MAX_FILE_BYTES or total_bytes > MAX_TOTAL_BYTES:
                raise ValueError("template exceeds the file count or byte budget")
            sources.append((src, relative))
            n += 1
    return sources


def unpublishable_markdown(relative):
    """Return why a published Markdown source cannot be built, or None.

    Only root pages and articles directly under writing/ reach llms-full.txt,
    llms.txt, search, the feed and the HTML companions. The sitemap lists every
    published file, so a nested page would be advertised but missing from
    everything that describes the site. The match is case-sensitive, so
    Writing/x.md is refused on every operating system. For the same reason a
    page named notes.MD is refused: the sitemap lists it, but every generator
    reads only the lowercase .md suffix.
    """
    path = relative.replace("\\", "/")
    if not path.lower().endswith(".md"):
        return None
    if not path.endswith(".md"):
        return (
            "template Markdown must use the lowercase .md suffix: %s would be listed "
            "in sitemap.xml but missing from llms-full.txt, llms.txt, search, the feed "
            "and the HTML companions" % path
        )
    parts = path.split("/")
    if len(parts) == 1 or (len(parts) == 2 and parts[0] == "writing"):
        return None
    return (
        "template Markdown must sit at the template root or directly in writing/: %s "
        "would be listed in sitemap.xml but missing from llms-full.txt, llms.txt, "
        "search and the feed" % path
    )


def verification_meta(cfg):
    """Return the homepage's Bing ownership meta tag, or nothing."""
    verification_files(cfg)  # validates every token before any is published
    token = (cfg.get("verification") or {}).get("bing_msvalidate", "")
    return PreEscapedMarkup('<meta name="msvalidate.01" content="%s">' % token if token else "")


def write_verification_files(out_dir, cfg):
    """Publish the configured Google and IndexNow proofs at the site root.

    A proof placed in template/ by hand would be checked as a page and listed
    in the sitemap; one written into site/ is removed by the next clean build.
    """
    verification = cfg.get("verification") or {}
    proofs = []
    if verification.get("google_html_file"):
        name = verification["google_html_file"]
        proofs.append((name, "google-site-verification: %s" % name))
    if verification.get("indexnow_key"):
        proofs.append((verification["indexnow_key"] + ".txt", verification["indexnow_key"]))
    for name, content in proofs:
        with open(os.path.join(out_dir, name), "w", encoding="utf-8", newline="") as proof:
            proof.write(content)


def build_site(template_dir, out_dir, cfg):
    """Build a complete site into an empty staging directory."""
    # Derived values are always set, so a template token for them is filled
    # even when a caller passes a bare config.
    supplied = cfg
    cfg = dict(cfg, EMAIL_URI=quote(cfg.get("EMAIL", ""), safe="@"),
               SITE_LANGUAGE=cfg.get("SITE_LANGUAGE") or DEFAULT_SITE_LANGUAGE,
               VERIFICATION_META=verification_meta(cfg))
    sources = [(src, os.path.join(out_dir, relative), relative)
               for src, relative in template_files(template_dir)]
    os.makedirs(out_dir, exist_ok=True)

    from publishing import publication_exclusions
    excluded = publication_exclusions(sources, fill, cfg)
    for _, _, relative in sources:
        # Drafts never reach the output, so only published Markdown has to fit
        # the flat layout every generator reads.
        if relative.replace('\\', '/').casefold() in excluded:
            continue
        problem = unpublishable_markdown(relative)
        if problem:
            raise ValueError(problem)
    published = {relative.replace('\\', '/') for _, _, relative in sources}
    cfg["SITE_FILES"] = {name for name in published if name.casefold() not in excluded}
    if cfg.get("PORTRAIT") and cfg["PORTRAIT"] not in published:
        raise ValueError("PORTRAIT names %s, which is not in template/" % cfg["PORTRAIT"])
    cfg["SHARED_DESIGN"] = False
    for src, _, relative in sources:
        if relative == "site.css":
            with open(src, encoding="utf-8", errors="replace") as css:
                cfg["SHARED_DESIGN"] = site_shell.is_shared_design(css.read())
    markup, text_tokens = site_shell.shell_tokens(cfg)
    # A fork's own config key keeps its value when a built-in token has its name.
    for key, value in [*text_tokens.items(), *((key, PreEscapedMarkup(value)) for key, value in markup.items())]:
        if key not in supplied:
            cfg[key] = value
    copied = 0
    plain_email_sources = {}
    for src, dst, relative in sources:
        if relative.replace('\\', '/').casefold() in excluded:
            continue
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        if src.lower().endswith(BINARY_SUFFIXES):
            with open(src, "rb") as a, open(dst, "wb") as b:
                b.write(a.read())
        else:
            try:
                with open(src, encoding="utf-8") as source:
                    t = source.read()
            except UnicodeDecodeError as exc:
                raise ValueError(
                    "template file is not UTF-8 text: %s; add its suffix to "
                    "BINARY_SUFFIXES or convert it" % relative.replace('\\', '/')
                ) from exc
            t = without_guidance(t, relative)
            for key in ("LINKEDIN_SLUG", "X_HANDLE"):
                # Filling an empty identifier would publish a link to nobody.
                if "{{%s}}" % key in t and not supplied.get(key):
                    raise ValueError("%s uses {{%s}}, but site.config.json has no value for it; remove "
                                     "that line from the template" % (relative.replace('\\', '/'), key))
            markdown = src.lower().endswith(('.md', '.txt'))
            filled = fill(t, cfg, plain_text=src.lower().endswith('.txt'), markdown=markdown)
            if src.lower().endswith('.md') and '{{EMAIL}}' in t:
                plain_email_sources[relative.replace('\\', '/')] = (
                    filled, fill(t, cfg, plain_text=True, markdown=True))
            with open(dst, "w", encoding="utf-8", newline="") as output:
                output.write(filled)
        copied += 1

    print("  filled %d files into site/" % copied)
    write_verification_files(out_dir, cfg)

    leftover = {}
    for dirpath, _, files in os.walk(out_dir):
        for f in files:
            # Match the copier: every non-binary file was filled, so a token
            # left in search.js, .htaccess, or _headers is still unfilled.
            if f.lower().endswith(BINARY_SUFFIXES):
                continue
            with open(os.path.join(dirpath, f), encoding="utf-8", errors="ignore") as source:
                t = source.read()
            for m in re.finditer(r"\{\{([A-Z0-9_]+)\}\}", t):
                leftover.setdefault(m.group(1), set()).add(f)
    if leftover:
        print("\n  UNFILLED PLACEHOLDERS (add these keys to site.config.json):")
        for k, where in sorted(leftover.items()):
            print("    {{%s}}  in %s" % (k, ", ".join(sorted(where))[:60]))
        # Publishing {{TOKEN}} verbatim is worse than publishing nothing: it
        # looks like a fact. Stop before any of it is promoted.
        raise ValueError("unfilled {{PLACEHOLDER}} tokens remain in the output: %s"
                         % ", ".join(sorted(leftover)))
    else:
        print("  no unfilled placeholders")

    # steps 2 through 6
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import a2a_agent_card
    a2a_agent_card.publish_agent_card(ROOT, out_dir, cfg)
    import build_llms_index
    if os.path.isfile(os.path.join(out_dir, "llms.txt")):
        build_llms_index.run(out_dir, cfg)
    import build_writing_html
    build_writing_html.run(out_dir, cfg)
    import build_pages
    build_pages.run(out_dir, cfg)
    import build_catalog
    build_catalog.run(out_dir, cfg)
    plain_email_sources = {path: variant for path, variant in plain_email_sources.items()
                           if path.casefold() not in ('writing.md', 'topics.md', 'search.md')
                           or not os.path.samefile(os.path.join(out_dir, path),
                                                   os.path.join(out_dir, path.casefold()))}
    import build_llms_full
    build_llms_full.run(out_dir, cfg, plain_email_sources)
    import build_sitemap
    build_sitemap.run(out_dir, cfg)
    import build_inventory
    build_inventory.run(out_dir, cfg)


def replace_output(staging_dir, output_dir):
    """Replace only output_dir, restoring the prior build if promotion fails."""
    parent = os.path.dirname(output_dir)
    backup = None
    backup_slot = None
    if os.path.lexists(output_dir):
        if is_link_like(output_dir) or not os.path.isdir(output_dir):
            raise OSError("refusing to replace site/ because it is not a real directory")
        backup_slot = tempfile.mkdtemp(prefix=".site-backup-", dir=parent)
        backup = os.path.join(backup_slot, "site")
        try:
            os.replace(output_dir, backup)
        except Exception:
            try:
                shutil.rmtree(backup_slot)
            except OSError as exc:
                print(
                    "  WARNING: the previous site was preserved, but an empty "
                    "backup slot could not be removed at %s: %s" % (backup_slot, exc),
                    file=sys.stderr,
                )
            raise
    try:
        os.replace(staging_dir, output_dir)
    except Exception:
        if backup is not None:
            try:
                os.replace(backup, output_dir)
            except Exception as restore_exc:
                raise OSError(
                    "site promotion failed and the previous site could not be "
                    "restored; recover it from %s" % backup
                ) from restore_exc
            try:
                os.rmdir(backup_slot)
            except OSError as exc:
                print(
                    "  WARNING: the previous site was restored, but an empty "
                    "backup slot could not be removed at %s: %s" % (backup_slot, exc),
                    file=sys.stderr,
                )
        raise
    if backup_slot is not None:
        try:
            shutil.rmtree(backup_slot)
        except OSError as exc:
            print(
                "  WARNING: new site was promoted, but the previous output "
                "could not be removed at %s: %s" % (backup_slot, exc),
                file=sys.stderr,
            )


def paths_overlap(first, second, path_module=os.path):
    """Compare resolved directories, allowing disjoint Windows drives."""
    first, second = path_module.normcase(first), path_module.normcase(second)
    try:
        common = path_module.commonpath([first, second])
    except ValueError:
        # Resolved paths are absolute; different drives have no common path.
        return False
    return common in {first, second}


def build_site_staged(template_dir, output_dir, cfg):
    """Generate in a sibling staging directory, then promote completed output."""
    template_real, output_real = os.path.realpath(template_dir), os.path.realpath(output_dir)
    if paths_overlap(template_real, output_real):
        raise ValueError("template and output directories must not overlap")
    parent = os.path.dirname(output_dir)
    os.makedirs(parent, exist_ok=True)
    staging = tempfile.mkdtemp(prefix=".site-build-", dir=parent)
    try:
        build_site(template_dir, staging, cfg)
        replace_output(staging, output_dir)
    finally:
        build_failed = sys.exc_info()[0] is not None
        if os.path.isdir(staging):
            try:
                shutil.rmtree(staging)
            except OSError as exc:
                if not build_failed:
                    raise
                print(
                    "  WARNING: the build failed, and its staging directory "
                    "could not be removed at %s: %s" % (staging, exc),
                    file=sys.stderr,
                )


def main(argv=None):
    configure()
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--version", action="version", version="%(prog)s " + __version__)
    parser.parse_args(argv)
    cfg = load_config()
    cfg = dict(cfg, **json_block(cfg))

    if not os.path.isdir(TEMPLATE):
        sys.exit("No template/ directory found.")

    try:
        build_site_staged(TEMPLATE, OUT, cfg)
    except (ValueError, OSError) as exc:
        print("build failed: %s" % exc, file=sys.stderr)
        return 1

    print("\n  done. Next: python scripts/quality_check.py")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
