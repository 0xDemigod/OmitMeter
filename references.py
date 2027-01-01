"""Needs that are not plain imports: paths, module names in strings, templates and members.

commitcheck reads the files and keeps the results. This module decides what a
need means for the commit.
"""
from functools import partial
import os
import posixpath
import re

import needs
import pyimports
import jsimports
import manifests
import pymembers
import jsmembers
import supply
import pages


_LARGE = 5 * 1024 * 1024
_PROJECT = ("manage.py", "pyproject.toml", "setup.py", "setup.cfg", "requirements.txt", "package.json")
# Django and packages for it bring these templates. A project may only replace them.
_PACKAGED_TEMPLATE = re.compile(r"(?:admin|admin_doc|rest_framework|debug_toolbar|django_filters|socialaccount)/.+"
                                r"|registration/(?:logged_out|password_\w+)\.\w+")
_MOST_MATCHES = 5
_BY_NAME = re.compile(r"(?:^|(?<=/))(templates|static|templatetags)/")
UNDEFINED = "without it the script gets undefined"


def _same(one, other):
    """Is it the same need, perhaps on another line?"""
    if isinstance(one, needs.Use) and isinstance(other, needs.Use):
        return one[1:4] == other[1:4]
    return type(one) is type(other) and one.what == other.what


class References:
    def __init__(self, check):
        self.check = check
        self.snapshot = check.snapshot
        self.supply = check.supply
        self.by_name = None
        self.lookups = {}

    def run(self, importer, affected):
        found = self.check.needs("commit", importer)
        if affected is None:
            self.supply.look_up(need.paths[0] for need in found.files)
        for need in found.files:
            self.file(importer, need, affected)
        for need in found.dotted:
            self.dotted(importer, need, affected)
        for need in found.templates:
            self.template(importer, need, affected)
        for need in found.patterns if affected is None else ():
            self.pattern(importer, need)

    def note(self, state, path, importer, need, reason):
        self.check.add(self.check.notes, state, path, importer, need, f"{need.what}; {reason}")

    def find(self, view, importer, need):
        """The same need in another version of the file, or None."""
        found, members = self.check.needs(view, importer), self.check.members(view, importer)
        options = (*(found.files + found.templates if found else ()), *(members.uses if members else ()))
        return next((other for other in options if _same(other, need)), None)

    def failed_before(self, importer, need):
        head = self.snapshot.head
        old = self.snapshot.renamed_from.get(importer, importer)
        need = self.find("head", old, need) or (self.taken_over(need) if old not in head else None)
        if isinstance(need, needs.File):
            return not any(path in head for path in need.paths)
        if isinstance(need, needs.Template):
            return not self.templates(need, head)
        return need is not None and bool(self.lookup("head", old).answer(old, need)[1])

    def taken_over(self, need):
        """The same need in a file that this commit changes or deletes, for code that moved to a new file."""
        s = self.snapshot
        for path in sorted((s.changed | s.head.keys() - s.commit) & s.head.keys()) if isinstance(need, needs.File) else ():
            if posixpath.basename(need.paths[0]) in (s.text("head", path) or ""):
                found = self.check.needs("head", path)
                other = next((other for other in (found.files if found else ()) if set(other.paths) & set(need.paths)), None)
                if other:
                    return other
        return None

    def file(self, importer, need, affected):
        if affected is not None and affected.isdisjoint(need.paths):
            return
        s = self.snapshot
        state, hits = s.locate([[path] for path in need.paths])
        if state == "committed" or s.committed(need.paths[0]):
            return
        path = hits[0] if hits else need.paths[0]
        source = self.supply.forgotten_source(path) if state != "gone" and (
            manifests.is_manifest(importer) or self.is_certain(importer, need)) else None
        if source:
            self.check.report(importer, need, None, ("untracked", [source]))
        elif state == "none":
            self.left_behind(importer, need)
        elif state == "ignored":
            if not ((manifests.is_manifest(importer) or pages.reads(importer)) and supply.in_output_folder(path, s.directories_kept)):
                self.check.report(importer, need, None, (state, hits))
        elif state in ("untracked", "gone") and self.supply.is_private(path):
            self.note("private", path, importer, need, "its name looks private")
        elif state == "untracked" and self.is_large(path):
            self.note("large", path, importer, need, "it is over 5 MiB")
        elif not self.is_certain(importer, need):
            self.note("ambiguous", path, importer, need, "the program may create it or do without it")
        elif state == "gone" and (need.leftover or (need.by_name and "/" in importer)) and not self.is_a_dependency(importer):
            # A plugin at the root may be installed from elsewhere. One in a workspace is for the packages around it.
            self.note("ambiguous", path, importer, need, "nothing may use this entry")
        elif state == "gone" and s.would_ignore(path):
            self.note("ambiguous", path, importer, need, "a build may create it")
        elif reason := None if need.optional else self.reason(path, importer):
            self.note("ambiguous", path, importer, need, reason)
        else:
            self.check.report(importer, need, None, (state, hits))

    def reason(self, path, importer):
        """Why the commit may lack a file on purpose that is named by its path, or None."""
        reason = self.supply.file_reason(path, importer)
        if reason or not pages.reads(importer) or self.snapshot.exempts(path):
            return reason
        sources, project = pages.sources(path), self.project(importer)
        made = pages.is_output(path) or (sources and any(
            posixpath.basename(other) in sources and other.startswith(project) for other in self.snapshot.commit))
        return "a build may create it" if made else None

    def left_behind(self, importer, need):
        """A file that moved may still count its paths from the folder it was in. For a page that is up to its server."""
        s = self.snapshot
        old = None if pages.reads(importer) else s.renamed_from.get(importer)
        before = self.find("head", old, need) if old else None
        if before and not s.commit.isdisjoint(before.paths) and self.is_certain(importer, need) and not (
                self.supply.file_reason(need.paths[0], importer)):
            self.check.broken(importer, importer, need, None, f"but {before.paths[0]!r} did not move with it")

    def is_certain(self, importer, need):
        """Does this surely fail without the file?"""
        if need.library and self.check.locate_python(importer, 0, need.library)[0] != "none":
            return False  # A function of this project may cope without it.
        first = self.check.run_first([importer]) if need.verb == "runs" and importer.endswith(".py") else ()
        return need.certain and not any("chdir" in (self.snapshot.text("commit", path) or "") for path in first)

    def is_a_dependency(self, manifest):
        """Does another package.json of the commit depend on this package?"""
        s = self.snapshot
        name = next((value for keys, value, _ in manifests.strings(s.text("commit", manifest) or "") if keys == ("name",)), None)
        others = [s.text("commit", path) or "" for path in sorted(s.commit)
                  if posixpath.basename(path) == "package.json" and path != manifest] if name else ()
        return any(keys[0].endswith("ependencies") and keys[1:] == (name,) for text in others if name in text
                   for keys, _, _ in manifests.strings(text) if keys)

    def is_large(self, path):
        try:
            return os.stat(os.path.join(self.snapshot.top, path)).st_size > _LARGE
        except OSError:
            return False

    def dotted(self, importer, need, affected):
        """The longest part of `a.b.c` that is a module decides. What follows is a name in it."""
        if need.runs and need.certain:
            _, hits = self.check.locate_python(importer, 0, need.name)
            if not hits or hits[0].endswith("/__init__.py"):
                main = pyimports.Ref(need.line, 0, need.name + ".__main__", (), need.optional, text=need.text)
                self.check.check_python(importer, main, affected)
        parts = need.name.split(".")
        for count in range(len(parts), 0, -1):
            module = ".".join(parts[:count])
            state, hits = self.check.locate_python(importer, 0, module)
            if state != "none":
                break
        else:
            return
        if need.certain:
            names = tuple(parts[count:count + 1])
            ref = pyimports.Ref(need.line, 0, module, names, need.optional, text=need.text)
            self.check.check_python(importer, ref, affected)
        elif affected is None and state == "untracked":
            self.note("ambiguous", hits[0], importer, need, "it may not be a module name")

    def templates(self, need, paths):
        """Files among `paths` that the name of a template, a static file or a tag library can stand for."""
        if need.folders:
            found = [posixpath.join(folder, need.name) for folder in need.folders]
            return [path for path in found if path in paths]
        if self.by_name is None:
            self.by_name = {}
            s = self.snapshot
            for path in sorted(s.commit | s.untracked | s.head.keys()):
                for match in _BY_NAME.finditer(path) if "node_modules/" not in path else ():
                    name = path[match.end():]
                    if match[1] == "templatetags":
                        name = re.sub(r"(?:/__init__)?\.py$", "", name).replace("/", ".")
                    self.by_name.setdefault((match[1], name), []).append(path)
        return [path for path in self.by_name.get((need.place, need.name), ()) if path in paths]

    def template(self, importer, need, affected):
        s = self.snapshot
        if self.templates(need, s.commit):
            return
        project = self.project(importer)
        for state, paths in (("untracked", s.untracked), ("gone", s.head)):
            hits = [path for path in self.templates(need, paths) if path.startswith(project) and not self.is_collected(path, need)]
            if hits and (affected is None or not affected.isdisjoint(hits)):
                if _PACKAGED_TEMPLATE.fullmatch(need.name) or self.is_packaged(importer, need, hits[0]):
                    self.note("ambiguous", hits[0], importer, need, "an installed package may supply it")
                elif (need.place == "templates" or not need.folders) and any(path.endswith("/" + need.name) for path in s.commit):
                    pass
                elif reason := self.reason(hits[0], importer) if pages.reads(importer) and not need.optional else None:
                    self.note("ambiguous", hits[0], importer, need, reason)
                else:
                    self.check.report(importer, need, None, (state, hits))
            if hits:
                return

    def is_collected(self, path, need):
        """Is this in a folder into which Django copies the static files of all apps, those of its admin among them?"""
        return need.place == "static" and path[:-len(need.name)] + "admin/css/base.css" in self.snapshot.untracked

    def is_packaged(self, importer, need, path):
        """Is what a page names installed, or may a package for Django bring it? django-crispy-forms has crispy_forms/ and crispy_forms_tags."""
        if not pages.reads(importer) or "/site-packages/" in path:
            return pages.reads(importer)
        if need.place != "templatetags" and "/" not in need.name:
            return False
        name = re.split("[/.]", need.name)[0].replace("_", "-").lower()
        packages = [other[len("django-"):] for other in self.check.declared("commit", importer) if other.startswith("django-")]
        return any(name == package or name.startswith(package + "-") for package in packages)

    def project(self, path):
        """The nearest folder above a file that holds a project, with a slash, or ""."""
        while "/" in path:
            path = path.rpartition("/")[0]
            if any(f"{path}/{name}" in self.snapshot.commit for name in _PROJECT):
                return path + "/"
        return ""

    def pattern(self, importer, need):
        names = pyimports.files(need.path) if importer.endswith(".py") else (
            [path for tier in jsimports.candidates(need.path) for path in tier])
        wanted = re.compile("|".join("[^/]+".join(map(re.escape, name.split("*"))) for name in names))
        matches = [path for path in sorted(self.snapshot.untracked) if wanted.fullmatch(path)]
        for path in matches[:_MOST_MATCHES]:
            self.note("ambiguous", path, importer, need, "part of the name is only known at run time")

    def new_lookup(self, view, script):
        reader = jsmembers if script else pymembers
        target = self.check.script_target if script else self.check.python_target
        return reader.Lookup(partial(self.check.members, view), partial(target, view))

    def lookup(self, view, importer):
        script = not importer.endswith(".py")
        if (view, script) not in self.lookups:
            self.lookups[view, script] = self.new_lookup(view, script)
        return self.lookups[view, script]

    def use(self, importer, need, affected):
        """Warn only when one version surely lacks the member and another surely has it."""
        s = self.snapshot
        path, problem = self.lookup("commit", importer).answer(importer, need)
        if not problem:
            return
        if self.lookup("work", importer).answer(importer, need)[1] == "":
            def works(view):
                return self.new_lookup(view, not importer.endswith(".py")).answer(importer, need)[1] == ""

            for edited in self.check.edits_needed(works):
                if affected is not None and edited not in affected:
                    continue
                reason = need.member and self.supply.member_reason(need.member, edited, importer, False)
                if reason:
                    self.note("ambiguous", edited, importer, need, reason)
                else:
                    self.check.warn("unstaged", edited, importer, need, None,
                                    f"{need.what}; the staged copy {problem}, the unstaged one is different")
            return
        old = s.renamed_from.get(importer, importer)
        source, left = self.lookup("head", old).answer(old, need)
        # A base class in another file may be what lost it.
        source = next((new for new, moved in s.renamed_from.items() if moved == source), source)
        culprit = source if source in s.commit else path
        if left == "" and (affected is None or culprit in affected):
            removed = problem.startswith("has no")
            reason = removed and need.member and self.supply.member_reason(need.member, culprit, importer, True)
            line = self.check.fails_at(importer, need.line, need.owners[:1], need.member) if removed and need.member else need.line
            if reason:
                self.note("ambiguous", culprit, importer, need, reason)
            elif line is None:
                self.note("optional", culprit, importer, need, UNDEFINED)
            else:
                self.check.broken(culprit, importer, need._replace(line=line), None,
                                  "which this commit removes" if removed else f"which now {problem}")
