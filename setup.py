"""Install a single, self-contained module; no global gitio namespace."""
from pathlib import Path
import runpy

from setuptools import setup
from setuptools.command.build_py import build_py


class Bundle(build_py):
    def run(self):
        super().run()
        pack = Path(__file__).parent / "tools" / "pack.py"
        code = runpy.run_path(str(pack))["bundle"]()
        (Path(self.build_lib)/"omitmeter.py").write_text(code, encoding="utf-8")


setup(cmdclass={"build_py":Bundle})
