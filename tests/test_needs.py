from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import needs


class CommandTests(unittest.TestCase):
    def check(self, line, expected):
        self.assertEqual(needs.command(line.split()), expected, line)

    def test_script_of_an_interpreter(self):
        for line in ("python tools/a.py", "python3.12 -u tools/a.py --fast", "/usr/bin/python3 tools/a.py",
                     "env CI=1 python tools/a.py", "node tools/a.py", "bash -e tools/a.py", "bun run tools/a.py",
                     "npx tsx tools/a.py"):
            self.check(line, ("file", "tools/a.py"))

    def test_program_that_starts_scripts_again(self):
        for line in ("nodemon a.js", "nodemon --watch src -e js,json a.js --port 1", "nodemon --exec ts-node a.js",
                     "nodemon -x node a.js", "ts-node-dev --respawn --transpile-only a.js", "tsx watch a.js",
                     "tsx watch --clear-screen=false a.js", "node --watch a.js", "babel-node a.js", "vite-node a.js",
                     "npx nodemon a.js", "dotenv -e .env -- node a.js", "env-cmd -f .env node a.js", "c8 node a.js"):
            self.check(line, ("file", "a.js"))
        for line in ("nodemon", "nodemon --watch src", "nodemon --exec make build", "tsx watch", "dotenv -- make a.js"):
            self.check(line, None)

    def test_commands_of_an_interpreter(self):
        for line in ("bun build a.ts --outdir out", "bun run a.ts", "deno run a.ts", "deno compile a.ts"):
            self.check(line, ("file", "a.ts"))

    def test_program_that_is_a_path(self):
        self.check("./build.sh --all", ("file", "./build.sh"))
        self.check("scripts/build.sh --all", ("file", "scripts/build.sh"))
        self.check("/opt/build.sh", None)
        self.check("make all", None)

    def test_module(self):
        self.check("python -m shop.audit --all", ("module", "shop.audit"))
        self.check("python -Im shop.audit", ("module", "shop.audit"))
        self.check("python -m", None)

    def test_value_of_an_option_is_not_the_script(self):
        for line in ("python -W error -X dev a.py", "python -bbW error a.py", "node --env-file .env a.py",
                     "node -C development a.py", "node --test-reporter spec a.py", "node -r ./hook.js a.py",
                     "ts-node -P tsconfig.build.json a.py", "tsx --tsconfig tsconfig.build.json a.py",
                     "bash -euo pipefail a.py", "ruby -I lib a.py", "ts-node --compiler-options {} a.py",
                     "ts-node --compilerOptions {} -D 2345 a.py", "babel-node --presets @babel/env --extensions .ts a.py"):
            self.check(line, ("file", "a.py"))
        for line in ("python -O a.py", "python -I a.py", "python -P a.py", "node --env-file=.env a.py"):
            self.check(line, ("file", "a.py"))

    def test_code_is_not_a_script(self):
        for line in ("python -c print(1)", "python -Ic print(1)", "bash -c ./a.sh", "bash -lc ./a.sh",
                     "node -e a.js", "node -pe a.js", "node --eval a.js", "python - a.py"):
            self.check(line, None)

    def test_builds(self):
        for line in ("npm run build", "npm run package", "make", "prisma generate", "npm run build:css", "sh tools/gen.sh"):
            self.assertTrue(needs.builds(line), line)
        for line in ("npm test", "git add package.json", "cat package-lock.json", "node rebuild.js"):
            self.assertFalse(needs.builds(line), line)

    def test_functions_that_run_a_command(self):
        for name in ("run", "sh", "run_command", "runCommand", "execa", "execaCommand", "check_call", "sudo", "RunScript"):
            self.assertTrue(needs.runs_commands(name), name)
        for name in ("it", "describe", "input", "flash", "markdown", "send", "cyan", "callback", "prune", "show"):
            self.assertFalse(needs.runs_commands(name), name)

    def test_unknown_words(self):
        self.assertIsNone(needs.command([None, "a.py"]))
        self.assertIsNone(needs.command(["python", None, "a.py"]))
        self.assertIsNone(needs.command(["python", "-m", None]))
        self.assertIsNone(needs.command([]))


if __name__ == "__main__":
    unittest.main()
