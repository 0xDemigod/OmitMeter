"""Files that only a page or a template names, from the staged commit to the report."""
import os
import unittest
from unittest import mock

import commitcheck
from test_commitcheck_references import ReferenceTests

GENERATOR = '<meta name="generator" content="Docutils 0.20">'


def page(*lines):
    return "<!doctype html>\n" + "\n".join(lines) + "\n"


class PageCase(ReferenceTests):
    def report(self, *args):
        """In this process, which is much faster, unless a certain build of the tool is to be tested."""
        return super().report(*args) if "OMITMETER_TOOL" in os.environ else commitcheck.check(self.root)

    def quiet(self, head, stage, work, *notes):
        """No warning, and these notes."""
        self.case(head, stage, work)
        self.assertEqual(self.notes(), list(notes))


class StaticPageTests(PageCase):
    def test_file_that_a_page_loads(self):
        for line, path in (('<script src="js/app.js"></script>', "site/js/app.js"), ('<link rel="stylesheet" href="css/a.css?v=2">', "site/css/a.css"),
                           ('<link rel="icon" href="../favicon.ico">', "favicon.ico"), ('<img src="my%20photo.jpg">', "site/my photo.jpg"),
                           ('<img srcset="a.png 1x, b.png 2x">', "site/b.png"), ('<video poster="a.jpg"></video>', "site/a.jpg")):
            with self.subTest(line=line):
                self.setUp()
                self.case({"site/a.png": "x\n"}, {"site/index.html": page(line)}, {path: "x\n"}, (path, "untracked", "site/index.html", 2))

    def test_file_that_a_page_does_not_need(self):
        self.quiet({"site/a.js": "x\n"}, {"site/index.html": page(
            '<script src="a.js"></script>', '<a href="about.html">About</a>', '<script src="/root.js"></script>', '<script src="https://cdn.example/b.js"></script>',
            '<!-- <script src="c.js"></script> -->', '<img src="{{ logo }}/d.png">', '<img src="e.png">')},
            {path: "x\n" for path in ("site/about.html", "root.js", "site/root.js", "site/b.js", "site/c.js", "site/d.png", "img/e.png", "site/f.png")})

    def test_removed_and_renamed_file(self):
        head = {"site/index.html": page('<link rel="stylesheet" href="a.css">'), "site/a.css": "p { color: red }\n", "site/other.html": page("x")}
        for new in ({}, {"site/b.css": head["site/a.css"]}, {"css/a.css": head["site/a.css"]}):
            with self.subTest(new=new):
                self.setUp()
                self.case(head, {"site/a.css": None, **new}, {}, ("site/a.css", "broken", "site/index.html", 2))
        fixed = {"site/index.html": page('<link rel="stylesheet" href="b.css">')}
        self.setUp()
        self.quiet(head, {"site/a.css": None, "site/b.css": "x\n", **fixed}, {})
        self.setUp()
        self.case(head, {"site/a.css": None, "site/b.css": "x\n"}, fixed, ("site/index.html", "unstaged", "site/index.html", 2))

    def test_address_of_a_removed_file_with_escapes(self):
        head = {"index.html": page('<img src="a%20b.png"><iframe src="demo/"></iframe>'), "a b.png": "x\n", "demo/index.html": page("x")}
        self.case(head, {"a b.png": None, "demo/index.html": None}, {},
                  ("a b.png", "broken", "index.html", 2), ("demo/index.html", "broken", "index.html", 2))

    def test_file_that_was_missing_before(self):
        self.quiet({"index.html": page('<img src="a.png">')}, {"index.html": page('<img src="a.png?1">', "more")}, {"a.png": "x\n"}, ("a.png", "already-missing"))

    def test_root_that_vite_serves(self):
        text = {"web/index.html": page('<link rel="icon" href="/logo.svg">', '<script type="module" src="/src/main.ts"></script>')}
        package = {"web/package.json": '{"devDependencies": {"vite": "5"}}\n'}
        self.case(package, text, {"web/src/main.ts": "x\n"}, ("web/src/main.ts", "untracked", "web/index.html", 3))
        self.setUp()
        self.case({"web/vite.config.ts": "export default {}\n", "web/src/main.ts": "x\n"}, text, {"web/public/logo.svg": "x\n"},
                  ("web/public/logo.svg", "untracked", "web/index.html", 2))
        self.setUp()
        self.quiet({**package, "web/src/main.ts": "x\n", "web/public/logo.svg": "x\n"}, text, {"web/logo.svg": "x\n", "src/main.ts": "x\n"})
        self.setUp()
        self.quiet({"package.json": package["web/package.json"]}, text, {"web/src/main.ts": "x\n", "src/main.ts": "x\n", "web/public/logo.svg": "x\n"})

    def test_file_that_a_build_makes(self):
        script = '{"scripts": {"build": "%s"}}\n'
        for head, line, path in (
                ({"package.json": "{}\n"}, '<script src="dist/app.js"></script>', "dist/app.js"), ({"dist/README.md": "x\n"}, '<script src="dist/app.js"></script>', "dist/app.js"),
                ({"scss/style.scss": "x\n"}, '<link rel="stylesheet" href="css/style.css">', "css/style.css"), ({"app.js": "x\n"}, '<script src="app.min.js"></script>', "app.min.js"),
                ({"app.ts": "x\n"}, '<script src="app.js"></script>', "app.js"), ({"src/app.tsx": "x\n"}, '<script src="js/app.js"></script>', "js/app.js"),
                ({"package.json": script % "esbuild src/a.ts --outfile=www/app.js"}, '<script src="www/app.js"></script>', "www/app.js"),
                ({"webpack.config.js": "const path = require('path');\nmodule.exports = { output: { path: path.join(__dirname, 'www'), filename: 'app.js' } };\n"},
                 '<script src="www/app.js"></script>', "www/app.js"),
                ({}, '<script src="assets/index-DiwrgTda.js"></script>', "assets/index-DiwrgTda.js"),
                ({"plot.py": "from pathlib import Path\n\n(Path(__file__).parent / 'plot.png').write_bytes(b'')\n"}, '<img src="plot.png">', "plot.png"),
                ({"settings.example.js": "x\n"}, '<script src="settings.js"></script>', "settings.js")):
            with self.subTest(path=path, head=head):
                self.setUp()
                self.quiet(head, {"index.html": page(line)}, {path: "x\n"}, (path, "ambiguous"))

    def test_source_of_another_project(self):
        self.case({"web/package.json": "{}\n", "app/package.json": "{}\n", "app/src/index.ts": "x\n"}, {"web/index.html": page('<script src="index.js"></script>')},
                  {"web/index.js": "x\n"}, ("web/index.js", "untracked", "web/index.html", 2))

    def test_forgotten_source_of_a_build(self):
        self.case({}, {"index.html": page('<script src="app.js"></script>')}, {"app.js": "x\n", "app.ts": "x\n"}, ("app.ts", "untracked", "index.html", 2))

    def test_pages_that_a_program_wrote(self):
        text = page('<link rel="stylesheet" href="style.css">')
        for path, words in (("coverage/index.html", ""), ("docs/_build/html/index.html", ""), ("dist/index.html", ""), ("docs/index.html", GENERATOR),
                            ("report/index.html", "<p>Report generated on 01-Jan-2026 by pytest-html</p>\n")):
            style = path.rpartition("/")[0] + "/style.css"
            with self.subTest(path=path):
                self.setUp()
                self.quiet({}, {path: text + words}, {style: "x\n"})
                self.setUp()
                self.quiet({path: text + words, style: "x\n"}, {style: None}, {})

    def test_ignored_file(self):
        text = {"index.html": page('<script src="env.js"></script>', '<script src="dist/app.js"></script>')}
        self.quiet({".gitignore": "env.js\ndist/\n"}, text, {"env.js": "x\n", "dist/app.js": "x\n"}, ("env.js", "ignored"))

    def test_element_that_handles_the_failure(self):
        self.quiet({}, {"index.html": page('<img src="a.png" onerror="this.remove()">')}, {"a.png": "x\n"}, ("a.png", "optional"))

    def test_page_that_moved_alone(self):
        text = page('<img src="a.png">', "text that Git recognizes\n" * 9)
        self.quiet({"index.html": text, "a.png": "x\n"}, {"index.html": None, "src/index.html": text}, {})
        self.setUp()
        self.case({"index.html": text, "a.png": "x\n"}, {"index.html": None, "a.png": None, "src/index.html": text}, {"src/a.png": "x\n"},
                  ("src/a.png", "untracked", "src/index.html", 2))

    def test_unchanged_pages_are_not_all_read(self):
        pages = {f"docs/{number}.html": page(f'<img src="{number}.png">') for number in range(10, 40)}
        self.commit({**pages, "docs/17.png": "x\n", "README": "x\n"})
        self.git("rm", "-q", "--", "docs/17.png")
        check = commitcheck._Check(commitcheck._Snapshot(self.root))
        check.run()
        self.assertEqual([(path, importer) for path, importer in check.warnings], [("docs/17.png", "docs/17.html")])
        self.assertEqual([path for path in pages if check.snapshot.index[path][1] in check.snapshot.blobs], ["docs/17.html"])

    def test_limit_for_pages(self):
        pages = {f"docs/{number}/index.html": page('<img src="../a.png">', str(number)) for number in range(5)}
        self.commit({"docs/a.png": "x\n", "index.html": page('<img src="docs/a.png">'), **pages})
        self.git("rm", "-q", "--", "docs/a.png")
        with mock.patch.object(commitcheck, "_MOST_PAGES", 3):
            check = commitcheck._Check(commitcheck._Snapshot(self.root))
            check.run()
        self.assertEqual([importer for _, importer in check.warnings], ["index.html", "docs/0/index.html", "docs/1/index.html"])
        self.assertEqual(check.skipped, {"(pages)": "read 3 of 6 pages"})


class TemplateTests(PageCase):
    def test_template_that_a_template_names(self):
        for text, path in (("{% extends 'base.html' %}", "web/templates/base.html"), ("{% include 'shop/row.html' %}", "web/templates/shop/row.html"),
                           ("{% from 'forms.html' import field %}", "web/templates/forms.html"), ("{% import 'forms.html' as f %}", "shop/templates/forms.html"),
                           ("{% extends '../base.html' %}", "web/templates/base.html")):
            with self.subTest(text=text):
                self.setUp()
                self.case({}, {"web/templates/web/a.html": "x\n" + text + "\n"}, {path: "x\n"}, (path, "untracked", "web/templates/web/a.html", 2))

    def test_template_that_is_not_needed(self):
        self.quiet({"site/templates/base.html": "x\n", "web/drafts/row.html": "x\n"}, {"web/templates/a.html": (
            "{% extends 'base.html' %}{% include 'row.html' %}{% raw %}{% include 'b.html' %}{% endraw %}{# {% include 'c.html' %} #}{% include name %}"
            "{% include ['d.html', 'e.html'] %}\n")},
            {path: "x\n" for path in ("web/templates/base.html", "web/templates/row.html", *(f"web/templates/{name}.html" for name in "bcde"))})
        self.setUp()
        self.quiet({}, {"web/templates/a.html": "{% include 'b.html' ignore missing %}\n"}, {"web/templates/b.html": "x\n"}, ("web/templates/b.html", "optional"))
        self.setUp()
        self.quiet({"api/pyproject.toml": "[project]\nname = 'api'\n"}, {"api/templates/a.html": "{% include 'b.html' %}\n"}, {"site/templates/b.html": "x\n"})

    def test_removed_and_renamed_template(self):
        head = {"web/templates/a.html": "{% extends 'base.html' %}\n", "web/templates/base.html": "a base\n"}
        for new in ({}, {"web/templates/layout.html": "a base\n"}):
            with self.subTest(new=new):
                self.setUp()
                self.case(head, {"web/templates/base.html": None, **new}, {}, ("web/templates/base.html", "broken", "web/templates/a.html", 1))
        self.setUp()
        self.quiet(head, {"web/templates/base.html": None, "site/templates/base.html": "a base\n"}, {})
        self.setUp()
        self.case(head, {"web/templates/base.html": None, "web/templates/layout.html": "a base\n"}, {"web/templates/a.html": "{% extends 'layout.html' %}\n"},
                  ("web/templates/a.html", "unstaged", "web/templates/a.html", 1))

    def test_template_that_a_package_brings(self):
        text = {"web/templates/a.html": "{% extends 'crispy_forms/base.html' %}\n"}
        self.quiet({"requirements.txt": "Django==5.0\ndjango-crispy-forms\n"}, text, {"web/templates/crispy_forms/base.html": "x\n"},
                   ("web/templates/crispy_forms/base.html", "ambiguous"))
        self.setUp()
        self.case({"requirements.txt": "Django==5.0\n"}, text, {"web/templates/crispy_forms/base.html": "x\n"},
                  ("web/templates/crispy_forms/base.html", "untracked", "web/templates/a.html", 1))
        self.setUp()
        self.quiet({}, {"templates/admin/index.html": "{% extends 'admin/base_site.html' %}\n"}, {"templates/admin/base_site.html": "x\n"},
                   ("templates/admin/base_site.html", "ambiguous"))

    def test_tag_library(self):
        text, tags = {"web/templates/a.html": "{% load static humanize %}\n{% load money from shop_tags %}\n"}, "shop/templatetags/shop_tags.py"
        self.case({"shop/templatetags/__init__.py": ""}, text, {tags: "x = 1\n", "shop/templatetags/humanize.py": "x = 1\n"}, (tags, "untracked", "web/templates/a.html", 2))
        self.setUp()
        self.quiet({tags: "x = 1\n"}, text, {"web/templatetags/shop_tags.py": "x = 1\n"})
        self.setUp()
        self.case({tags: "x = 1\n", **text}, {tags: None}, {}, (tags, "broken", "web/templates/a.html", 2))
        self.setUp()
        self.quiet({tags: "x = 1\n", **text}, {tags: None, "requirements.txt": "django-shop\n"}, {}, (tags, "ambiguous"))

    def test_static_file_of_django(self):
        text = {"web/templates/a.html": "{% load static %}\n<link href=\"{% static 'css/a.css' %}\">\n"}
        for path in ("web/static/css/a.css", "shop/static/css/a.css", "static/css/a.css"):
            with self.subTest(path=path):
                self.setUp()
                self.case({"manage.py": ""}, text, {path: "x\n"}, (path, "untracked", "web/templates/a.html", 2))
        for head in ({"shop/static/css/a.css": "x\n"}, {"assets/css/a.css": "x\n"}):
            with self.subTest(head=head):
                self.setUp()
                self.quiet({"manage.py": "", **head}, text, {"static/css/a.css": "x\n"})
        self.setUp()
        self.case({**text, "static/css/a.css": "x\n"}, {"static/css/a.css": None}, {}, ("static/css/a.css", "broken", "web/templates/a.html", 2))

    def test_static_files_that_django_collected(self):
        text = {"web/templates/a.html": "<link href=\"{% static 'css/a.css' %}\"><link href=\"{% static 'pkg/b.css' %}\">\n"}
        copies = {path: "x\n" for path in ("static/admin/css/base.css", "static/css/a.css", "static/pkg/b.css")}
        self.quiet({"manage.py": ""}, text, copies)
        self.setUp()
        self.case({"manage.py": ""}, text, {**copies, "web/static/css/a.css": "x\n"}, ("web/static/css/a.css", "untracked", "web/templates/a.html", 1))

    def test_static_file_beside_the_templates(self):
        for call in ("url_for('static', filename='css/a.css')", "url_for('static', path='/css/a.css')"):
            text = {"web/templates/shop/a.html": "<link href=\"{{ %s }}\">\n" % call}
            for path in ("web/static/css/a.css", "static/css/a.css"):
                with self.subTest(call=call, path=path):
                    self.setUp()
                    self.case({"docs/css/a.css": "x\n"}, text, {path: "x\n"}, (path, "untracked", "web/templates/shop/a.html", 1))
            self.setUp()
            self.quiet({"web/static/css/a.css": "x\n"}, text, {"static/css/a.css": "x\n"})
            self.setUp()
            self.quiet({}, text, {"other/static/css/a.css": "x\n"})

    def test_static_file_that_a_build_makes(self):
        for head, name, path in (({}, "dist/app.js", "web/static/dist/app.js"), ({"web/static/a.scss": "x\n"}, "a.css", "web/static/a.css"),
                                 ({"package.json": '{"scripts": {"css": "tailwindcss -i in.css -o ./web/static/out.css"}}\n'}, "out.css", "web/static/out.css")):
            with self.subTest(path=path):
                self.setUp()
                self.quiet(head, {"web/templates/a.html": "{%% static '%s' %%}\n" % name}, {path: "x\n"}, (path, "ambiguous"))

    def test_templates_of_other_programs(self):
        self.case({}, {"roles/web/templates/site.conf.j2": "{% include 'ssl.conf.j2' %}\n"}, {"roles/web/templates/ssl.conf.j2": "x\n"},
                  ("roles/web/templates/ssl.conf.j2", "untracked", "roles/web/templates/site.conf.j2", 1))
        self.setUp()
        self.case({}, {"tools/gen/model.py.jinja": "{% import 'macros.jinja' as m %}\n"}, {"tools/gen/macros.jinja": "x\n"},
                  ("tools/gen/macros.jinja", "untracked", "tools/gen/model.py.jinja", 1))
        self.setUp()
        self.quiet({"tools/macros.jinja": "x\n"}, {"tools/gen/model.py.jinja": "{% import 'macros.jinja' as m %}\n"}, {"tools/gen/macros.jinja": "x\n", "other/macros.jinja": "x\n"})

    def test_what_the_report_says(self):
        self.commit({"README": "x\n"})
        self.stage({"web/templates/a.html": "{% extends 'base.html' %}\n{% load tags %}\n{{ url_for('static', filename='a.css') }}\n"})
        self.write({"web/templates/base.html": "x\n", "web/templatetags/tags.py": "x = 1\n", "web/static/a.css": "x\n"})
        self.assertEqual([row["detail"] for row in super().report()["warnings"]], ["names 'a.css'", "extends 'base.html'", "loads 'tags'"])


if __name__ == "__main__":
    unittest.main()
