# Contributing to OmitMeter

Start with the [open issues](https://github.com/0xDemigod/OmitMeter/issues). If you're trying a different idea, a small example of the problem is more useful than a long proposal.

## Run it locally

Fork the repo, clone your fork and create a branch. From the project root:

```sh
python3 omitmeter.py --demo
python3 -m unittest discover -s tests -v
```

Use Python 3.9+ and Git 2.35+. The runtime has no third-party dependencies. For changes to the report, regenerate the synthetic example and run the dashboard checks with Node 18+:

```sh
python3 -c "import omitmeter as m; from pathlib import Path; Path('docs/demo.html').write_text(m.dashboard(m.analyze(*m.sample_history(), demo=True)), encoding='utf-8')"
node tests/dashboard.cjs docs/demo.html
```

Open `docs/demo.html` in a browser too. Check the two gaps on the timeline and try a 5% alert budget. The saved verdict should not change.

## Send a patch

- Keep the change focused. For a bug, add a small failing case and show what passes after the fix.
- If you touch ranking, compare both hidden-file recovery and intact alerts on the [same snapshots](docs/validation.md#four-public-repository-sanity-checks). Don't train on later commits or tune to a single repo.
- Use synthetic examples or public history. Reports include file paths and commit IDs. Check the diff for private details before you push.
- Open a pull request against `main`. Link the issue, describe the result and list the checks you ran.

A negative result is useful. If an experiment makes the warnings worse, post the counts on the issue instead of forcing a code change.
