# extras

Optional tools: kept, working and tested, but **not on the daily path** (the VPS timer runs
`deploy/brief.sh`, which needs only `scripts/`). Each one can be dropped without touching the
brief.

| Script | What it is for |
| --- | --- |
| `run_headless.py` | The laptop's daily brief with LM Studio: starts its server, loads the model, runs `scripts/make_brief.py`, stops the server ([usage](../docs/usage.md#extrasrun_headlesspy--the-laptops-daily-command-with-lm-studio)). |
| `run_stats.py` | Counts for a saved run (`digests/.runs/<label>/`): numbers only, safe to paste. The counting lives in `xmd/summary/stats.py`, which `run_system.py --stats` also prints. |
| `freeze_export.py` | Rebuilds a fixed past window from the database, for reproducible model comparisons. |
| `check_ai_spammers.py` | Lists the handles of `sources/x.md` that are on a public "blocked for AI reply" list (accounts that spam automated AI replies). Reads only. |

Run them from the repo root, as the scripts in `scripts/`: `python extras\run_headless.py --24h`.
