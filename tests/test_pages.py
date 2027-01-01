"""Files, templates and libraries that HTML pages and templates name."""
from pathlib import Path
import random
import sys
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import pages

VITE = '{"devDependencies": {"vite": "^5.0.0"}}'


def files(text, path="site/index.html", others=None):
    return [(need.line, need.text, need.paths) for need in pages.parse(path, text, (others or {}).get).files]


def paths(text, path="site/index.html", others=None):
    return [found for _, _, all_paths in files(text, path, others) for found in all_paths]


def names(text, path="web/templates/web/page.html"):
    return [(need.line, need.what) for need in pages.parse(path, text, {}.get).templates]


class PageTests(unittest.TestCase):
    def test_elements_that_load_a_file(self):
        for text, path in (
                ('<script src="app.js"></script>', "app.js"), ("<SCRIPT defer SRC=app.js></SCRIPT>", "app.js"),
                ("<script\n  type = module\n  src = 'js/app.js'\n></script>", "js/app.js"),
                ('<link rel="stylesheet" href="css/a.css">', "css/a.css"), ('<link href="a.css" rel="Alternate StyleSheet"/>', "a.css"),
                ('<link rel="shortcut icon" href="favicon.ico">', "favicon.ico"), ('<link rel="apple-touch-icon" href="i.png">', "i.png"),
                ('<link rel="manifest" href="site.webmanifest">', "site.webmanifest"), ('<link rel=preload as=font href=a.woff2>', "a.woff2"),
                ('<link rel="modulepreload" href="a.mjs">', "a.mjs"), ('<img alt="a > b" src="img/a.png">', "img/a.png"),
                ("<img src=a.png/>", "a.png/"), ('<img src="a.png"/>', "a.png"), ('<source src="a.webm" type="video/webm">', "a.webm"),
                ('<video src="a.mp4"></video>', "a.mp4"), ('<video poster="a.jpg"></video>', "a.jpg"), ('<audio src="a.ogg"></audio>', "a.ogg"),
                ('<iframe src="map.html"></iframe>', "map.html"), ('<object data="a.svg"></object>', "a.svg")):
            with self.subTest(text=text):
                self.assertEqual(paths(text), ["site/" + path.replace("a.png/", "a.png/index.html")])

    def test_elements_and_attributes_that_load_nothing(self):
        for text in ('<a href="about.html">', '<link rel="canonical" href="a.html">', '<link rel="next" href="b.html">', '<link href="a.css">',
                     '<div src="a.js">', '<script data-src="a.js"></script>', '<img data-src="a.png">', '<img src>', '<img src="">',
                     "</script src='a.js'>", '<form action="send.php">', '<base target="_blank">', "<", "<img", '<img src="a.png"', "a < b > c"):
            with self.subTest(text=text):
                self.assertEqual(files(text), [])

    def test_candidates_for_several_sizes(self):
        for text, expected in (
                ('<img srcset="a.png 1x, b.png 2x">', ["a.png", "b.png"]), ('<source srcset="a.webp">', ["a.webp"]),
                ('<img src="s.png" srcset="\n  a.png 480w,\n  b.png 800w\n">', ["s.png", "a.png", "b.png"]),
                ('<img srcset="a.png, b.png 2x">', ["a.png", "b.png"]), ('<img srcset="a.png 1x,b.png 2x">', ["a.png", "b.png"]),
                ('<img srcset="data:image/png;base64,AA== 1x, b.png 2x">', ["b.png"]), ('<img srcset=" , ">', []),
                ('<img srcset="{{ one }} 1x, b.png 2x">', [])):
            with self.subTest(text=text):
                self.assertEqual(paths(text), ["site/" + name for name in expected])

    def test_addresses(self):
        for value, expected in (
                ("../img/a.png", ["img/a.png"]), ("./a.png", ["site/a.png"]), (" a.png ", ["site/a.png"]), ("a.png?v=2#x", ["site/a.png"]),
                ("my%20logo.png", ["site/my logo.png"]), ("a&amp;b.png", ["site/a&b.png"]), ("img\\a.png", ["site/img/a.png"]),
                ("demo/", ["site/demo/index.html"]), ("../../a.png", []), ("/a.png", []), ("//cdn.example/a.png", []), ("#x", []), ("?x", []),
                ("https://cdn.example/a.png", []), ("data:image/png;base64,AA==", []), ("blob:x", []), ("about:blank", []),
                ("../node_modules/a/a.png", []), ("a\0.png", []), ("x" * 600 + ".png", [])):
            with self.subTest(value=value):
                self.assertEqual(paths(f'<img src="{value}">'), expected)

    def test_values_that_are_filled_in(self):
        for value in ("{{ logo }}", "{{ base }}/a.png", "img/{% if dark %}dark{% endif %}.png", "<%= logo %>", "<?php echo $logo ?>/a.png", "${logo}",
                      "{{ url('a', b=\"c.png\") }}", "{# a #}a.png"):
            with self.subTest(value=value):
                self.assertEqual(paths(f'<img src="{value}"><img src="b.png">'), ["site/b.png"])
                self.assertEqual(paths(f'<img {value} src="b.png">'), ["site/b.png"])
        self.assertEqual(paths("<img src={{ logo }}><img src={% static 'a.png' %} id=x><img src=b.png>"), ["site/b.png"])
        self.assertEqual(paths('{{ "<img src=\'a.png\'>" }}<img src="b.png">'), ["site/b.png"])
        self.assertEqual(paths('{{ not closed <img src="b.png">'), ["site/b.png"])

    def test_text_that_is_no_element(self):
        image, kept = '<img src="a.png">', '<img src="b.png">'
        for text in (f"<!-- {image} -->", f"<!--[if lt IE 9]>{image}<![endif]-->", f"<script>x = '{image}'</script>", f"<style>{image}</style>",
                     f"<template>{image}<template>{image}</template>{image}</template>", f"<noscript>{image}</noscript >",
                     f"<textarea>{image}</TextArea>", f"<title>{image}</title>", f"<script>'</scripts>'{image}</script>", "<!-->", "<!--->"):
            with self.subTest(text=text):
                self.assertEqual(paths(text + kept), ["site/b.png"])
        self.assertEqual(paths(f"<!-- {image}"), [])
        self.assertEqual(paths(f"<script>{image}"), [])

    def test_base(self):
        for base, expected in (('<base href="assets/">', ["site/assets/a.png"]), ('<base href="assets/x.html">', ["site/assets/a.png"]),
                               ('<base href="../">', ["a.png"]), ('<base href="/">', []), ('<base href="https://cdn.example/">', []),
                               ('<base href="{{ root }}">', []), ('<base target="_top">', ["site/a.png"]),
                               ('<base href="one/"><base href="two/">', ["site/one/a.png"])):
            with self.subTest(base=base):
                self.assertEqual(paths(base + '<img src="a.png">'), expected)
        self.assertEqual(paths('<base href="/"><script src="src/a.ts"></script>', others={"site/package.json": VITE}),
                         ["site/src/a.ts", "site/public/src/a.ts"])

    def test_root_that_vite_serves(self):
        text = '<script type="module" src="/src/main.ts"></script>'
        for others in ({"site/vite.config.ts": ""}, {"site/vite.config.mjs": "x"}, {"site/package.json": VITE}):
            with self.subTest(others=others):
                self.assertEqual(paths(text, others=others), ["site/src/main.ts", "site/public/src/main.ts"])
        for others in ({}, {"vite.config.ts": ""}, {"site/package.json": '{"devDependencies": {"vitest": "1"}}'}, {"site/package.json": "{"}):
            with self.subTest(others=others):
                self.assertEqual(paths(text, others=others), [])
        self.assertEqual(paths('<img src="/../logo.svg">', "index.html", {"vite.config.js": ""}), ["logo.svg", "public/logo.svg"])
        self.assertEqual(paths('<img src="logo.svg">', "index.html", {"vite.config.js": ""}), ["logo.svg", "public/logo.svg"])

    def test_public_folder_of_create_react_app(self):
        self.assertEqual(files('<link rel="icon" href="%PUBLIC_URL%/favicon.ico">', "public/index.html"), [(1, "favicon.ico", ("public/favicon.ico",))])

    def test_lines_and_repeated_names(self):
        text = '<!--\n-->\n<img\n  alt="x\n"\n  src="a.png?1">\n<img src="a.png?2"><img src="{{\n}}">\n<img src="b.png">'
        self.assertEqual(files(text), [(6, "a.png", ("site/a.png",)), (9, "b.png", ("site/b.png",))])

    def test_element_that_handles_the_failure(self):
        found = pages.parse("a.html", '<img src="a.png" onerror="this.remove()"><img src="b.png">', {}.get).files
        self.assertEqual([(need.text, need.optional) for need in found], [("a.png", True), ("b.png", False)])

    def test_generated_pages(self):
        for text in ('<meta name="generator" content="Docutils 0.20">', "<META content='x' NAME='Generator'>", "<!-- Generated by javadoc (17) -->",
                     "<p>Report generated on 01-Jan-2026 by pytest-html</p>", "<p>coverage.py v7.4, created at 2026-01-02 10:00</p>"):
            with self.subTest(text=text):
                self.assertEqual(files(text + '<img src="a.png">'), [])
        self.assertEqual(paths('<p>Created by Jo. Built with care.</p><meta name="description" content="generator"><img src="a.png">'), ["site/a.png"])

    def test_files_that_are_read(self):
        for path in ("index.html", "docs/a.htm", "web/templates/a.html", "web/templates/mail/a.txt", "roles/web/templates/a.conf.j2", "gen/a.py.jinja"):
            self.assertTrue(pages.reads(path), path)
        for path in ("a.txt", "a.md", "templates.txt", "web/templates/a.py", "a.html.bak", "dist/index.html", "coverage/lcov-report/index.html",
                     "htmlcov/index.html", "docs/_build/html/index.html", "node_modules/a/a.html", "_site/index.html"):
            self.assertFalse(pages.reads(path), path)

    def test_output_and_sources(self):
        for path in ("docs/assets/index-DiwrgTda.js", "docs/assets/index-BZk3a1-x.css", "static/js/main.8f3b2c1d.chunk.js", "web/dist/app.js",
                     "app/app-7GDJZ3XQ.js", "playwright-report/a.js"):
            self.assertTrue(pages.is_output(path), path)
        for path in ("js/jquery-3.6.0.min.js", "img/team-Portrait.png", "img/photo-20260115.jpg", "img/hero-section2.png", "css/theme-facebook.css", "a.js"):
            self.assertFalse(pages.is_output(path), path)
        self.assertLessEqual({"a.scss", "a.less"}, pages.sources("css/a.css"))
        self.assertLessEqual({"a.js", "a.ts"}, pages.sources("js/a.min.js"))
        self.assertNotIn("a.js", pages.sources("js/a.js"))
        self.assertEqual(pages.sources("img/a.png"), set())

    def test_words_for_a_search(self):
        for path, name in (("site/a.png", "a.png"), ("site/my logo.png", "my%20logo.png"), ("site/demo/index.html", "demo/"), ("x/a&b.js", "a&amp;b.js"),
                           ("shop/templatetags/shop_tags.py", "shop_tags"), ("web/templates/base.html", "base.html")):
            self.assertIn(name, pages.words(path))
        for path in ("shop/models.py", "shop/templatetags/__init__.py"):
            self.assertEqual(pages.words(path), [])


class TemplateTests(unittest.TestCase):
    def test_templates_named_by_a_template(self):
        for text, what in (
                ('{% extends "base.html" %}', "extends 'base.html'"), ("{%- extends 'base.html' -%}", "extends 'base.html'"),
                ('{% include "shop/row.html" %}', "includes 'shop/row.html'"), ('{%include "a.html"%}', "includes 'a.html'"),
                ('{% include "a.html" with item=row only %}', "includes 'a.html'"), ("{% include 'a.html' without context %}", "includes 'a.html'"),
                ('{% import "forms.html" as forms %}', "imports 'forms.html'"), ('{% import "a.html" as a with context %}', "imports 'a.html'"),
                ("{% from 'forms.html' import field, label as l %}", "imports 'forms.html'")):
            with self.subTest(text=text):
                self.assertEqual(names("x\n" + text), [(2, what)])

    def test_names_that_are_not_known(self):
        for text in ("{% extends layout %}", '{% extends "a.html" if x else "b.html" %}', '{% include "a/" ~ name %}', '{% include "a"|add:b %}',
                     '{% include ["a.html", "b.html"] %}', "{% include %}", '{% include "" %}', '{% import "a.html" %}', "{% from x import y %}", "{% block extends %}",
                     '{# {% include "a.html" %} #}', '{% comment %}{% include "a.html" %}{% endcomment %}', '{% comment "why" %}{% include "a.html" %}{% endcomment %}',
                     '{% raw %}{% include "a.html" %}{% endraw %}', '{%- raw -%}{% include "a.html" %}{%- endraw -%}', '{% raw %}{% include "a.html" %}',
                     '{% verbatim x %}{% include "a.html" %}{% endverbatim x %}', "{% include 'a.html'", "{% load %}", "{% load from x %}",
                     '{% static path %}', '{% static "img/" %}', '{% static "a"|add:b %}', "{{ url_for('home', filename='a.css') }}",
                     "{{ url_for('admin.static', filename='a.css') }}", "{{ url_for('static', filename=name) }}", "{{ url_for('static', filename='a/' + b) }}",
                     "{{ url_for('static', filename='../a.css') }}"):
            with self.subTest(text=text):
                self.assertEqual(names(text), [])
                self.assertEqual(names(text + "{% endraw %}{% include 'b.html' %}"), [(1, "includes 'b.html'")])

    def test_missing_template_that_is_allowed(self):
        found = pages.parse("templates/a.html", "{% include 'a.txt' ignore missing %}{% include 'b.txt' %}", {}.get).templates
        self.assertEqual([(need.name, need.optional) for need in found], [("a.txt", True), ("b.txt", False)])

    def test_libraries(self):
        self.assertEqual(names("{% load shop_tags %}\n{% load money from shop.prices %}{% load static i18n cart humanize %}"),
                         [(1, "loads 'shop_tags'"), (2, "loads 'shop.prices'"), (2, "loads 'cart'")])

    def test_static_files(self):
        for text in ("{% static 'css/a.css' %}", '<link href="{% static "css/a.css" %}?v=1">', "{% static 'css/a.css' as url %}", "{{ static('css/a.css') }}",
                     "{{ url_for('static', filename='css/a.css') }}", '{% set a = url_for("static", v=1, filename="css/a.css", _external=True) %}',
                     "{{ url_for('static', path='/css/a.css') }}", "<!-- {% static 'css/a.css' %} -->"):
            with self.subTest(text=text):
                self.assertEqual(names(text), [(1, "names 'css/a.css'")])
        found = pages.parse("web/templates/web/a.html", "{{ url_for('static', filename='a.css') }}{% static 'b.css' %}", {}.get).templates
        self.assertEqual([need.folders for need in found], [("web/static", "static"), ()])

    def test_template_beside_this_one(self):
        found = pages.parse("web/templates/shop/a.html", "{% extends '../base.html' %}{% include './row.html' %}", {}.get).files
        self.assertEqual([(need.what, need.paths) for need in found],
                         [("extends '../base.html'", ("web/templates/base.html",)), ("includes './row.html'", ("web/templates/shop/row.html",))])

    def test_templates_outside_a_templates_folder(self):
        found = pages.parse("tools/gen/model.py.jinja", "{% import 'macros.jinja' as m %}", {}.get).templates
        self.assertEqual([need.folders for need in found], [("tools/gen", "tools", "")])
        self.assertEqual(names("{% extends 'base.html' %}", "site/index.html"), [])
        self.assertEqual(files('<img src="a.png">', "web/templates/a.html.j2"), [])


class HostileTextTests(unittest.TestCase):
    def test_time_on_text_made_to_be_slow(self):
        parts = ("<", "<a", "<a ", "<a b", '<a b="', "<a b='", "<a b=", "<a b = ", "<!--", "<!-", "<script>", "<script ", "</script", "<template>", "{{", "{%", "{#",
                 "<%", "<?", "${", "{% raw %}", "{% raw", "{% include", '{% include "', "{% load ", "{{ url_for('static',", "{{ url_for('static', a=1, ", "{{ static(",
                 '<img srcset="', '<img srcset=",', '<img src="{{', "<img src={{", "&amp;", "%20", "a=b ", "' \"", "\n", " ", ",", "/", ">", '<img src="a">',
                 '<base href="', "generated ", "created ", "<meta ", "<meta name=")
        for part in parts:
            for text in (part * 30_000, '<img srcset="' + part * 30_000 + '">', "<img src='" + part * 30_000, "{% include '" + part * 30_000 + "' %}"):
                with self.subTest(part=part, start=text[:20]):
                    start = time.process_time()
                    pages.parse("templates/a.html", text, {}.get)
                    self.assertLess(time.process_time() - start, 1.5)

    def test_random_text_raises_nothing(self):
        rng = random.Random(7)
        parts = ("<", ">", "/", "=", '"', "'", "{{", "}}", "{%", "%}", "{#", "#}", "<!--", "-->", "script", "img", "src", "srcset", "link", "rel", "base", "href", "a.png",
                 " ", "\n", ",", "template", "raw", "endraw", "include", "extends", "load", "from", "static", "url_for('static', filename=", ")", "\ud800", "\0", "&#0;", "%", "é")
        for _ in range(4_000):
            text = "".join(rng.choices(parts, k=rng.randrange(40)))
            found = pages.parse("templates/a.html", text, {}.get)
            self.assertTrue(all(need.line <= text.count("\n") + 1 for need in (*found.files, *found.templates)), text)


if __name__ == "__main__":
    unittest.main()
