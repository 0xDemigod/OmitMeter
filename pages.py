"""Files that HTML pages name, and the templates, static files and tag libraries that templates of Django and Jinja name.

Only what stands in the text counts. What a template engine, a script or a server fills in is left out.
"""
import bisect
import html
import posixpath
import re
from urllib.parse import quote, unquote

import jsimports
import manifests
import needs
import supply


_PAGES = (".html", ".htm")
_ENGINES = (".j2", ".jinja", ".jinja2")
_OTHERS = (".txt", ".xml", ".md")
# The files that parse() reads, for `git grep`.
SEARCHED = (*(f":/*{suffix}" for suffix in _PAGES + _ENGINES), *(f":/*templates/*{suffix}" for suffix in _OTHERS))

_LOADS = {"script": ("src",), "link": ("href",), "img": ("src", "srcset"), "source": ("src", "srcset"), "video": ("src", "poster"),
          "audio": ("src",), "track": ("src",), "embed": ("src",), "iframe": ("src",), "object": ("data",)}
_RELATIONS = {"stylesheet", "icon", "apple-touch-icon", "apple-touch-icon-precomposed", "mask-icon", "manifest", "preload", "modulepreload"}
# Browsers take what is in these for text, or do not load it.
_ONLY_TEXT = {name: re.compile(rf"<(/?){name}(?=[\s/>])", re.I)
              for name in ("script", "style", "template", "noscript", "textarea", "title", "xmp", "iframe")}
_ELSEWHERE = re.compile(r"[A-Za-z][\w+.-]*:|//|[#?]|$")
_MOST_NAMES = 2000

# What a template engine fills in or leaves out, and how that ends.
_ENDS = {"{{": "}}", "{%": "%}", "{#": "#}", "<%": "%>", "<?": "?>", "${": "}"}
_FILLED = r"\{[{%#]|<[%?]|\$\{"
_NEXT = re.compile(rf"<!--|</?([A-Za-z][^\s/>]*)|{_FILLED}")
_FILLED_HERE = re.compile(_FILLED)
_STATEMENT = re.compile(r"\{[{%#]")
_VALUE_ENDS = {'"': re.compile(f'"|{_FILLED}'), "'": re.compile(f"'|{_FILLED}"), "": re.compile(rf"[\s>]|{_FILLED}")}
_GAP = re.compile(r"[\s/]*")
_NAME = re.compile(r"[^\s/>=][^\s/>={]*")
_EQUALS = re.compile(r"\s*=\s*")

_UNTOUCHED = {word: re.compile(rf"\{{%[-+]?\s*end{word}\b") for word in ("comment", "raw", "verbatim")}
_NAMED = re.compile(r"""(extends|include|import|from|static)\s*(?:"([^"]+)"|'([^']+)')(?:\s*$|\s+(\w+)\s*(\w*))""")
# What may follow the name. Anything else changes it.
_FOLLOWS = {"extends": ("",), "include": ("", "with", "only", "ignore", "without"), "import": ("as",), "from": ("import",), "static": ("", "as")}
_VERBS = {"extends": "extends", "include": "includes", "import": "imports", "from": "imports"}
_STATIC = re.compile(r"""(?<![\w.])(?:(url_for)\(\s*["']static["']\s*,\s*(?:\w+\s*=\s*[\w.]+\s*,\s*){0,5}(?:filename|path)\s*=|static\()"""
                     r"""\s*(?:"([^"]+)"|'([^']+)')\s*[,)]""")
_LIBRARY = re.compile(r"\w+(?:\.\w+)*")
_OF_DJANGO = {"static", "staticfiles", "admin_static", "i18n", "l10n", "tz", "cache", "humanize", "log", "flatpages", "admin_urls", "admin_list",
              "admin_modify", "admin_filters", "comments", "future"}

_GENERATED = re.compile(r"""<meta\s(?:[^>]{0,500}\s)?name\s*=\s*["']?generator\b|\bgenerated\s+(?:by|with|using|at|on|from)\b"""
                        r"""|\bcreated\s+(?:using\b|at\s+\d)""", re.I)
_OUTPUT = re.compile(r"(?:^|/)(?:_site|_build|htmlcov|storybook-static|[\w.-]+-report)/")
# Bundlers put a hash of the content in names: main.8f3b2c1d.js, index-DiwrgTda.css.
_HASHED = re.compile(r"[.-](?:(?=[0-9]*[a-f])(?=[a-f]*[0-9])[0-9a-f]{8,}|(?![A-Z][a-z]+\.)(?=[\w-]*[A-Z])(?=[\w-]*[a-z0-9])[\w-]{8})"
                     r"(?:\.(?:chunk|bundle|min))?\.\w+$")
_MADE_FROM = {".css": (".scss", ".sass", ".less", ".styl", ".pcss", ".postcss"), ".js": (".ts", ".tsx", ".mts", ".jsx", ".coffee")}
_VITE = ("vite.config.js", "vite.config.ts", "vite.config.mjs", "vite.config.mts", "vite.config.cjs", "vite.config.cts")


def _is_template(path):
    return path.endswith(_ENGINES) or (path.endswith(_PAGES + _OTHERS) and "templates" in path.split("/")[:-1])


def is_output(path):
    """Would a build or a test runner write a file with this name? Git may have others of that folder."""
    return supply.in_output_folder(path, ()) or _OUTPUT.search(path) is not None or _HASHED.search(path) is not None


def reads(path):
    """Is this a page or a template that somebody may have written?"""
    return (path.endswith(_PAGES) or _is_template(path)) and not is_output(path)


def sources(path):
    """Names of files from which a build makes a style sheet or a script with this name."""
    stem, suffix = posixpath.splitext(posixpath.basename(path))
    plain = re.sub(r"[.-]min$", "", stem)
    return {plain + other for other in _MADE_FROM.get(suffix, ())} | ({plain + suffix} if plain != stem else set())


def words(path):
    """Texts of which a page or template has one if it names this file."""
    folder, name = posixpath.split(path)
    if name.endswith(".py"):
        return [name[:-3]] if "templatetags" in folder.split("/") and name != "__init__.py" else []
    found = [name, quote(name, errors="surrogateescape"), html.escape(name)]
    return found + [posixpath.basename(folder) + "/"] if name == "index.html" and folder else found


class _Reader:
    """Goes through a text once, so that no text can make it slow."""

    def __init__(self, text):
        self.text = text
        self.missing = set()
        self.breaks = [match.start() for match in re.finditer("\n", text)]

    def line(self, position):
        return bisect.bisect_left(self.breaks, position) + 1

    def after(self, end, position):
        """Where the text goes on after the next `end`, or None without one."""
        found = -1 if end in self.missing else self.text.find(end, position)
        if found < 0:
            self.missing.add(end)
            return None
        return found + len(end)

    def value(self, position):
        """An attribute value, or None if a part of it is filled in, where it starts and where the text goes on."""
        quoted = self.text[position:position + 1]
        quoted = quoted if quoted in _VALUE_ENDS else ""
        start = position = position + len(quoted)
        known = True
        while match := _VALUE_ENDS[quoted].search(self.text, position):
            end = _ENDS.get(match.group())
            if not end:
                return self.text[start:match.start()] if known else None, start, match.start() + len(quoted)
            known, position = False, self.after(end, match.end()) or match.end()
        return None, start, None

    def attributes(self, position):
        """The attributes of a tag, as {name: (value, where it starts)}, and where the text goes on. That is None in a tag without end."""
        found, text = {}, self.text
        while position is not None:
            position = _GAP.match(text, position).end()
            following = text[position:position + 1]
            if following in ("", ">"):
                return found, position + 1 if following else None
            filled = _FILLED_HERE.match(text, position)
            if filled:
                position = self.after(_ENDS[filled.group()], filled.end()) or filled.end()
                continue
            name = _NAME.match(text, position)
            position = name.end() if name else position
            equals, value = _EQUALS.match(text, position), ("", position)
            if equals:
                *value, position = self.value(equals.end())
            if name:
                found.setdefault(name.group().lower(), tuple(value))
        return found, None

    def elements(self):
        """Yield the name and the attributes of every start tag that a browser acts on."""
        text, position = self.text, 0
        while match := _NEXT.search(text, position):
            opening, position = match.group(), match.end()
            if opening == "<!--":
                position = self.after("-->", position - 2)
            elif opening in _ENDS:
                position = self.after(_ENDS[opening], position) or position
            else:
                name = match[1].lower()
                found, position = self.attributes(position)
                if position is not None and opening[1] != "/":
                    yield name, found
                    position = self.end_of(name, position) if name in _ONLY_TEXT else position
            if position is None:
                return

    def end_of(self, name, position):
        """Where an element ends that holds only text."""
        depth = 1
        for match in _ONLY_TEXT[name].finditer(self.text, position):
            depth += -1 if match[1] else name == "template"
            if not depth:
                return match.start()
        return None

    def statements(self):
        """Yield ({{ or {%, what is in it, where it starts) for what a template engine acts on."""
        position = 0
        while match := _STATEMENT.search(self.text, position):
            opening, start = match.group(), match.end()
            position = self.after(_ENDS[opening], start)
            if position is None:
                position = start
                continue
            inner = self.text[start:position - 2].strip("-+ \t\r\n")
            word = re.match(r"\w*", inner).group() if opening == "{%" else ""
            if word in _UNTOUCHED:
                end = _UNTOUCHED[word].search(self.text, position)
                if not end:
                    return
                position = end.start()
            elif opening != "{#":
                yield opening, inner, start


def _candidates(value):
    """The addresses in a srcset: each may have a size after it, and a comma ends it."""
    found, wanted = [], True
    for word in value.split():
        if not wanted:
            _, comma, word = word.partition(",")
            wanted = bool(comma)
        if wanted and word.strip(","):
            found.append(word.strip(","))
            wanted = word.endswith(",")
    return found


def _address(value):
    """The path in an address, or None if it is on another host or in this page."""
    value = html.unescape(value).strip().replace("\\", "/")
    return None if _ELSEWHERE.match(value) else unquote(re.split("[?#]", value, maxsplit=1)[0]).replace("%PUBLIC_URL%/", "", 1)


def _served(folder, read):
    """The folders where /logo.svg can be, if Vite serves this one."""
    package = read(posixpath.join(folder, "package.json"))
    served = any(read(posixpath.join(folder, name)) is not None for name in _VITE) or jsimports.declares(package or "", "vite")
    return (folder, posixpath.join(folder, "public")) if served else ()


def _files(path, reader, read):
    """Files that the browser loads for a page."""
    folder, base, named = posixpath.dirname(path), None, {}
    for name, attributes in reader.elements():
        if name == "base" and "href" in attributes and base is None:
            base = attributes["href"][0] or ""
            if not base or (_address(base) is None):
                return []
        related = (attributes.get("rel", ("",))[0] or "").lower().split()
        for attribute in _LOADS.get(name, ()) if name != "link" or not _RELATIONS.isdisjoint(related) else ():
            value, start = attributes.get(attribute, ("", 0))
            for address in _candidates(value or "") if attribute == "srcset" else [value or ""]:
                address = _address(address)
                if address and len(named) < _MOST_NAMES:
                    named.setdefault(address, (start, "onerror" in attributes))
    found, served, before = [], _served(folder, read), posixpath.dirname(_address(base) + "x") if base else ""
    for address, (start, optional) in named.items():
        place = posixpath.join(before, address) + ("index.html" if address.endswith("/") else "")
        folders = [folder, *served[1:]]
        if place.startswith("/"):
            place, folders = posixpath.normpath(place).lstrip("/"), served
        places = dict.fromkeys(filter(None, (manifests._inside(above, place) for above in folders)))
        if places:
            found.append(needs.File(reader.line(start), tuple(places), address, optional=optional))
    return found


def _above(path):
    """The folders around a file, from the nearest to the root."""
    parts = path.split("/")[:-1]
    return ["/".join(parts[:count]) for count in range(len(parts), -1, -1)]


def _templates(path, reader):
    """Templates, static files and libraries that a template asks its engine for, and the templates that it names by their place."""
    found, beside, folders = {}, {}, _above(path)
    while "templates" in folders[0].split("/"):
        del folders[0]
    own = () if _in_templates(path) else tuple(folders)
    for opening, inner, start in reader.statements():
        if len(found) + len(beside) >= _MOST_NAMES:
            break
        line = reader.line(start)
        for call in _STATIC.finditer(inner):
            name = jsimports._join("", (call[2] or call[3]).lstrip("/"))
            if name:
                places = tuple(posixpath.join(folder, "static") for folder in folders) if call[1] else ()
                found.setdefault(("static", name), needs.Template(line, name, places, verb="names", place="static"))
        match = _NAMED.match(inner) if opening == "{%" else None
        if match and (match[4] or "") in _FOLLOWS[match[1]]:
            kind, name = match[1], match[2] or match[3]
            optional = (match[4], match[5]) == ("ignore", "missing")
            if kind == "static":
                name = "" if name.endswith("/") else jsimports._join("", name.lstrip("/"))
                if name:
                    found.setdefault((kind, name), needs.Template(line, name, verb="names", place=kind))
            elif name.startswith(("./", "../")):
                places = manifests._inside(posixpath.dirname(path), name)
                if places:
                    beside.setdefault(name, needs.File(line, (places,), name, _VERBS[kind], optional))
            else:
                found.setdefault(("templates", name), needs.Template(line, name, own, optional, _VERBS[kind]))
        elif opening == "{%" and inner.startswith("load"):
            given = inner.split()[1:]
            for name in given[-1:] if given[-2:-1] == ["from"] and len(given) > 2 else given:
                if _LIBRARY.fullmatch(name) and name not in _OF_DJANGO and "from" not in given[:1]:
                    found.setdefault(("templatetags", name), needs.Template(line, name, verb="loads", place="templatetags"))
    return list(beside.values()), list(found.values())


def _in_templates(path):
    return "templates" in path.split("/")[:-1]


def parse(path, text, read):
    """What a page or a template names, as needs.Found. `read` gives the text of another file, or None."""
    reader = _Reader(text)
    files = _files(path, reader, read) if path.endswith(_PAGES) and not _GENERATED.search(text) else []
    beside, templates = _templates(path, reader) if _is_template(path) else ([], [])
    return needs.Found(files=(*files, *beside), templates=tuple(templates))
