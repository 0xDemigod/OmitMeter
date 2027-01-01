"""Bundle imports in separate scopes so the portable CLI needs no local modules."""
from pathlib import Path
from textwrap import indent

ROOT = Path(__file__).resolve().parents[1]


def bundle():
    def read(file):
        return (ROOT / file).read_text(encoding="utf-8")

    main = read("omitmeter.py")
    assets = {name: read(name) for name in ("dashboard.html", "style.css", "dashboard.js")}
    intro = "\n".join(("# " + s).rstrip() for s in read("LICENSE").splitlines())
    git_import = "from gitio import read_repo, tracked_paths, unstaged_paths, untracked_paths"
    assert main.count("ASSETS = None") == main.count(git_import) == 1
    main = main.replace(git_import, read("gitio.py"))
    names = ("conventions", "pairs", "intent", "contextio", "terms", "evidence", "neighbors",
             "patterns", "needs", "pyimports", "jsimports", "pymembers", "pyrefs", "jsrefs", "jsmembers",
             "manifests", "supply", "pages", "references", "commitcheck")
    local = {"import " + name for name in names}
    for name in names:
        statement = "import " + name + "\n"
        assert main.count(statement) == 1
        content = read(name + ".py")
        # gitio and earlier modules live in the outer scope of this portable script.
        content = "".join(line for line in content.splitlines(True)
                          if not line.startswith("from gitio import ") and line.strip() not in local)
        module = (f"def _load_{name}():\n" + indent(content, "    ")
                  + "\n    from types import SimpleNamespace\n"
                  + "    return SimpleNamespace(**locals())\n"
                  + f"{name} = _load_{name}()\n")
        main = main.replace(statement, module)
    main = main.replace("ASSETS = None", "ASSETS = " + ascii(assets))
    return main.replace("#!/usr/bin/env python3", "#!/usr/bin/env python3\n" + intro)


if __name__ == "__main__":
    (ROOT / "dist").mkdir(exist_ok=True)
    (ROOT / "dist" / "omitmeter.py").write_bytes(bundle().encode("utf-8"))  # the same line endings on Windows
