# HANDS orchestration benchmark

Run from the checkout with Python 3.11+ on Linux and the local `pdftotext` and `pdftoppm` tools available.

```sh
python -m benchmarks.compare --runs 6 --output comparison.json
```

The benchmark uses fixed synthetic sources. Separate workspaces exercise direct orchestration and the product Engine for an original file edit, the five-file Workbench price revision, and standalone Markdown report production. The report-only adapter lives in this benchmark. The product does not expose it as a built-in capability.

The direct and HANDS package paths share the production renderer and run the same verifier once before and once after publication. Internal action journals are excluded from unexpected user-visible changes. One synthetic failure for each path checks rejection before publication and recovery through an explicit fresh attempt. Timings do not measure human effort, a model-driven workflow, concurrency, or crash guarantees.
