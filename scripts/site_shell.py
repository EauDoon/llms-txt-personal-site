"""The parts every page shares: theme, header, footer, contact routes.

template/index.html, template/404.html, the generated pages and the articles
all take these from here, so one change reaches the whole site. A template
token such as {{SITE_HEADER}} is filled from shell_tokens(); generated pages
call the same functions.

A template without site.css, such as a fork made before it existed, still
builds: its generated pages carry FALLBACK_STYLE inline instead.
"""
import html
import re
from urllib.parse import quote, urlsplit

# name: (light, dark) values. Text and link colors keep at least 4.5:1 against
# --bg and --surface in both schemes; tests/test_site_shell.py measures them.
THEMES = {
    "spruce": {
        "bg": ("#fbfcfb", "#101413"), "surface": ("#eef3f0", "#19201e"),
        "fg": ("#17201d", "#e7edea"), "muted": ("#52605b", "#a2b0ab"),
        "line": ("#d5dfda", "#2c3633"), "accent": ("#0b6a4c", "#7dd3ae"),
        "on-accent": ("#ffffff", "#0d1b16"),
    },
    "cobalt": {
        "bg": ("#fbfcfe", "#0f1219"), "surface": ("#edf1f9", "#181d28"),
        "fg": ("#151a26", "#e6eaf4"), "muted": ("#535c70", "#a2abc0"),
        "line": ("#d5dcea", "#2b3345"), "accent": ("#1f4bc4", "#9cb7ff"),
        "on-accent": ("#ffffff", "#0c1430"),
    },
    "ember": {
        "bg": ("#fcfcfc", "#131416"), "surface": ("#f1f2f3", "#1d1f22"),
        "fg": ("#1b1d21", "#ebecee"), "muted": ("#595e66", "#a9aeb6"),
        "line": ("#dbdee2", "#31353a"), "accent": ("#a63c17", "#f2a585"),
        "on-accent": ("#ffffff", "#2a0f05"),
    },
    "plum": {
        "bg": ("#fdfbfc", "#151115"), "surface": ("#f5eff3", "#201a20"),
        "fg": ("#221a20", "#f0e8ee"), "muted": ("#665962", "#b6a8b2"),
        "line": ("#e4d8e0", "#382e37"), "accent": ("#8c2a62", "#eda6cb"),
        "on-accent": ("#ffffff", "#2b0a1d"),
    },
    "graphite": {
        "bg": ("#fcfcfc", "#121212"), "surface": ("#f0f0f0", "#1d1d1d"),
        "fg": ("#1a1a1a", "#ececec"), "muted": ("#5a5a5a", "#ababab"),
        "line": ("#dadada", "#333333"), "accent": ("#2e2e2e", "#e0e0e0"),
        "on-accent": ("#ffffff", "#161616"),
    },
}
DEFAULT_THEME = "spruce"

# Core pages offered in the header, in order, when the build publishes them.
HEADER_PAGES = (("profile", "Profile"), ("writing", "Writing"), ("search", "Search"), ("contact", "Contact"))
GENERATED_PAGES = {"writing", "search"}
PORTRAIT_SUFFIXES = (".jpg", ".jpeg", ".png", ".webp", ".avif")

FALLBACK_STYLE = """<style>
:root { color-scheme: light dark; font: 17px/1.65 system-ui,sans-serif; }
body { max-width: 48rem; padding: 2rem 1.25rem; margin: auto; overflow-wrap: anywhere; }
a { color: light-dark(#1646ad,#94bbff); } :focus-visible { outline: 3px solid currentColor; outline-offset: 4px; }
input,button,select { font: inherit; padding: .6rem; max-width: 100%; min-height: 44px; box-sizing: border-box; }
input,select { width: 100%; } form { display: grid; gap: .75rem; } label { display: block; }
.skip { position: absolute; top: -5rem; } .skip:focus { top: .5rem; }
.site-nav ul,.site-footer ul { display: flex; flex-wrap: wrap; gap: 0 1.25rem; padding: 0; list-style: none; }
.meta span,.meta a { margin-right: .75rem; }
pre,.table-scroll { overflow-x: auto; max-width: 100%; }
@media print { nav,.skip { display: none; } }
</style>"""


def validate_theme(value):
    if not isinstance(value, str) or value not in THEMES:
        raise ValueError("THEME must be one of: %s" % ", ".join(THEMES))
    return value


def theme_tokens(name):
    """Return the CSS custom properties of one theme."""
    return "\n".join("  --%s: light-dark(%s, %s);" % (key, light, dark)
                     for key, (light, dark) in THEMES[name].items())


def validate_portrait(value):
    """Return a safe template-relative image path, or raise ValueError."""
    if (not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*(/[A-Za-z0-9][A-Za-z0-9._-]*)*", value)
            or not value.lower().endswith(PORTRAIT_SUFFIXES)):
        raise ValueError("PORTRAIT must be the path of a %s file inside template/, such as portrait.jpg"
                         % ", ".join(PORTRAIT_SUFFIXES))
    return value


def validate_profiles(value):
    """Check the optional PROFILES list of extra profile links."""
    if not isinstance(value, list):
        raise ValueError("PROFILES must be an array of objects with label and url")
    seen = set()
    for item in value:
        if not isinstance(item, dict) or set(item) != {"label", "url"}:
            raise ValueError("every PROFILES entry needs exactly a label and a url")
        label, url = item["label"], item["url"]
        # The label lands in Markdown tables and prose, where punctuation
        # would turn into markup.
        if not isinstance(label, str) or not re.fullmatch(r"[^\W_](?:[\w .&'+-]{0,38}[\w+])?", label) or "_" in label:
            raise ValueError("a PROFILES label must be a short plain name, such as GitHub")
        if label.casefold() in seen | {"linkedin", "x"}:
            raise ValueError("PROFILES repeats %s; LinkedIn and X have their own config keys" % label)
        seen.add(label.casefold())
        try:
            parsed = urlsplit(url) if isinstance(url, str) else None
            valid = (parsed and parsed.scheme == "https" and parsed.hostname and not parsed.username
                     and not parsed.password and (parsed.port or True)
                     and re.fullmatch(r"[A-Za-z0-9:/?=&%.~@_+-]+", url))
        except ValueError:
            valid = False
        if not valid:
            raise ValueError("the PROFILES url for %s must be a plain https:// address" % label)
        if url[-1] in ".?:":
            # Text that links itself leaves the last mark out of the address.
            raise ValueError("the PROFILES url for %s ends in %s, which links would drop; write it as %%%02X"
                             % (label, url[-1], ord(url[-1])))
    return value


def profile_links(cfg):
    """Return every public profile as (label, purpose, url, spoken) in display order."""
    links = []
    if cfg.get("LINKEDIN_SLUG"):
        url = "https://www.linkedin.com/in/%s" % cfg["LINKEDIN_SLUG"]
        links.append(("LinkedIn", "Professional network", url, "LinkedIn at %s." % url))
    if cfg.get("X_HANDLE"):
        links.append(("X", "Public discussion", "https://x.com/%s" % cfg["X_HANDLE"],
                      "Public discussion on X at @%s." % cfg["X_HANDLE"]))
    for item in cfg.get("PROFILES") or []:
        links.append((item["label"], item["label"], item["url"], "%s at %s." % (item["label"], item["url"])))
    return links


def contact_routes(cfg):
    """Return the profile sentences that follow the email address in an answer."""
    return " ".join(spoken for _, _, _, spoken in profile_links(cfg))


def has_file(cfg, name):
    return name in cfg.get("SITE_FILES", ())


def is_shared_design(css):
    """Tell template/site.css from a stylesheet of the same name that a fork wrote for its homepage."""
    return ".site-header" in css


def head_assets(cfg):
    """Return the stylesheet and icon tags, or the inline style of an old template."""
    tags = ['<link rel="stylesheet" href="/site.css">' if cfg.get("SHARED_DESIGN") else FALLBACK_STYLE]
    if has_file(cfg, "favicon.svg"):
        tags.append('<link rel="icon" href="/favicon.svg" type="image/svg+xml">')
    return "\n".join(tags)


def site_header(cfg, current=None):
    """Return the header with the site name and the main navigation."""
    items = []
    for stem, label in HEADER_PAGES:
        if stem in GENERATED_PAGES or has_file(cfg, stem + ".md"):
            here = ' aria-current="page"' if stem == current else ""
            items.append('<li><a href="/%s.html"%s>%s</a></li>' % (stem, here, label))
    home = ' aria-current="page"' if current == "index" else ""
    return ('<header class="site-header">\n<a class="site-name" href="/"%s>%s</a>\n'
            '<nav class="site-nav" aria-label="Site"><ul>%s</ul></nav>\n</header>'
            % (home, html.escape(cfg.get("FULL_NAME", "")), "".join(items)))


def site_footer(cfg, source=None, email=True):
    """Return the footer: contact, review date, and the machine-readable copies."""
    esc = html.escape
    address = cfg.get("EMAIL", "")
    lines = ['<footer class="site-footer">']
    if email and address:
        lines.append('<p>Contact: <a href="mailto:%s">%s</a></p>' % (quote(address, safe="@"), esc(address)))
    if cfg.get("LAST_UPDATED"):
        lines.append('<p>Site last updated: <time datetime="{0}">{0}</time></p>'.format(esc(cfg["LAST_UPDATED"])))
    links = []
    if source:
        links.append('<li><a href="%s">This page in Markdown</a></li>' % esc(source, quote=True))
    links += ['<li><a href="/llms.txt">Index for AI assistants</a></li>',
              '<li><a href="/feed.xml">Subscribe to the writing feed</a></li>']
    lines += ['<ul>%s</ul>' % "".join(links), "</footer>"]
    return "\n".join(lines)


def social_image(cfg):
    """Return the link-preview image tag for a configured portrait."""
    if not cfg.get("PORTRAIT"):
        return ""
    return '<meta property="og:image" content="https://%s/%s">\n<meta property="og:image:alt" content="%s">' % (
        html.escape(cfg["DOMAIN"], quote=True), cfg["PORTRAIT"], html.escape(portrait_alt(cfg), quote=True))


def portrait_alt(cfg):
    return cfg.get("PORTRAIT_ALT") or "Portrait of %s" % cfg["FULL_NAME"]


def initials(cfg):
    """Return one or two letters for the icon, from the given and family names."""
    letters = [next((char for char in str(cfg.get(key) or "") if char.isalnum()), "")
               for key in ("GIVEN_NAME", "FAMILY_NAME")]
    return "".join(letters).upper()[:2] or "?"


def shell_tokens(cfg):
    """Return ({token: markup}, {token: plain text}) for the template files."""
    esc = html.escape
    links = profile_links(cfg)
    social = []
    if cfg.get("X_HANDLE"):
        handle = esc(cfg["X_HANDLE"], quote=True)
        social += ['<meta property="profile:username" content="%s">' % handle,
                   '<meta name="twitter:creator" content="@%s">' % handle]
    if cfg.get("PORTRAIT"):
        social.append(social_image(cfg))
    portrait = ""
    if cfg.get("PORTRAIT"):
        portrait = '<img class="portrait" src="/%s" alt="%s">' % (
            cfg["PORTRAIT"], esc(portrait_alt(cfg), quote=True))
    theme = cfg.get("THEME") or DEFAULT_THEME
    markup = {
        "HEAD_ASSETS": head_assets(cfg),
        "SITE_HEADER": site_header(cfg),
        "SITE_HEADER_HOME": site_header(cfg, "index"),
        "SITE_FOOTER": site_footer(cfg),
        "SITE_FOOTER_HOME": site_footer(cfg, "/profile.md" if has_file(cfg, "profile.md") else None, email=False),
        "SOCIAL_META": "\n".join(social),
        "HOME_PORTRAIT": portrait,
        "HOME_PROFILE_LINKS": " ".join('<a rel="me" href="%s">%s</a>' % (esc(url, quote=True), esc(label))
                                      for label, _, url, _ in links),
        "THEME_TOKENS": theme_tokens(theme),
        "THEME_ACCENT": THEMES[theme]["accent"][0],
    }
    handles = "".join(
        ", X handle **@%s**" % cfg["X_HANDLE"] if label == "X"
        else ", %s %s" % (label, url)  # a whole URL, so an underscore in it is never emphasis
        for label, _, url, _ in links)
    text = {
        "INITIALS": initials(cfg),
        "CONTACT_ROUTES": contact_routes(cfg),
        "PROFILE_LINK_ROWS": "\n".join("| %s | %s |" % (label, url) for label, _, url, _ in links),
        "CONTACT_LINK_ROWS": "\n".join("| %s | %s |" % (purpose, url) for _, purpose, url, _ in links),
        "IDENTITY_HANDLES": handles,
    }
    return markup, text
