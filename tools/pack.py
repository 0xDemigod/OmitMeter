"""Combine the standard-library Python program and its static viewer."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def bundle():
    def read(file):
        return (ROOT / file).read_text(encoding="utf-8")
    main = read("omitmeter.py")
    assets = {name:read(name) for name in ("dashboard.html", "style.css", "dashboard.js")}
    intro = "\n".join("# "+s for s in read("LICENSE").splitlines())
    assert main.count("ASSETS = None") == main.count("from gitio import read_repo, tracked_paths") == 1
    main = main.replace("from gitio import read_repo, tracked_paths",read("gitio.py"))
    main = main.replace("ASSETS = None","ASSETS = "+ascii(assets))
    return main.replace("#!/usr/bin/env python3","#!/usr/bin/env python3\n"+intro)


if __name__ == "__main__":
    (ROOT/"dist").mkdir(exist_ok=True)
    (ROOT/"dist"/"omitmeter.py").write_text(bundle(), encoding="utf-8")
