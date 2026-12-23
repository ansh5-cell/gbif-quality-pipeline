# Stage 12: Airflow runs the whole pipeline

Stages 8–11 are separate scripts. **Airflow** runs them as one **DAG**: the steps in order, on a schedule, with retries, timeouts, and a web page showing every run and every step's log.

```
request_download → wait_for_download → fetch_download → apply_snapshot
                 → refresh_seeds → dbt_build → load_bigquery
```

| step | runs | notes |
|---|---|---|
| `request_download` | `stage8_bulk_download.py --request-only` | asks GBIF for a fresh bulk download and passes the key on (XCom) |
| `wait_for_download` | `stage8_bulk_download.py --check` (a **sensor**) | GBIF builds the file in about an hour; the sensor checks every 10 minutes, for up to 12 hours |
| `fetch_download` | `stage8_bulk_download.py --key` | resumes a partial file; skips one that's already complete |
| `apply_snapshot` | `stage9_apply_snapshot.py` | re-checks only what changed (Stage 9) |
| `refresh_seeds` | `stage10_build_seeds.py` | rule catalogue, plus titles for new datasets |
| `dbt_build` | `stage10_dbt.py` | models plus 39 data tests and 2 unit tests; **a failed test stops the run here**, so nothing unchecked reaches BigQuery |
| `load_bigquery` | `stage11_load_bigquery.py` | loads the marts, then checks BigQuery = DuckDB |

The DAG is [`orchestration/dags/gbif_quality_pipeline.py`](../orchestration/dags/gbif_quality_pipeline.py). The folder isn't called `airflow/`, because a folder with that name in the project would hide the real `airflow` package from Python. A test in a fresh environment caught exactly that.

## Running it

```bash
orchestration/run_local.sh          # scheduler + web UI, at http://localhost:8081
```

It runs **on this computer only**:
- The web UI listens on 127.0.0.1, without a login.
- Airflow's own database and logs are in `.airflow/` (gitignored).
- The DAG starts **paused**, so nothing runs until you switch it on.

Two settings, set once:

```bash
orchestration/run_local.sh variables set gbif_user <your GBIF username>
orchestration/run_local.sh variables set bigquery_project gbif-quality
```

The GBIF password stays in the macOS Keychain and the Google sign-in stays in gcloud's credentials, so **Airflow never stores a secret**. A test checks that the DAG file doesn't contain one.

To process a download you already have, without asking GBIF:

```bash
orchestration/run_local.sh dags trigger gbif_quality_pipeline -c '{"snapshot_key": "0011978-261214114630708"}'
```

## Design decisions

- **Airflow has its own environment** (`.venv-airflow`, from `orchestration/requirements.txt` plus Airflow's official constraints file).
  - Airflow pins several hundred packages. In the pipeline's environment it would fight with pandas, DuckDB and dbt.
  - Each step runs the pipeline's scripts with **the pipeline's own Python** (`.venv/bin/python`). Airflow only schedules, retries and watches, which is how teams normally run it. A test checks that every step uses the pipeline's Python.
- **No Docker.** The official Docker setup runs 5+ containers, which is too much for one laptop. `airflow standalone` runs the same scheduler, web server and DAG processor in one command.
- **Weekly, Mondays 07:00 UTC.** GBIF refreshes its index about once a week, and asking more often returns the same download. Stage 9 found this: a re-request returned the identical key.
- **`max_active_runs=1`.** Two runs must never write the state database at the same time.
- **`catchup=False`.** A missed week isn't re-run, because the next snapshot already contains it.
- **The sensor runs in `reschedule` mode.** Between checks it gives up its worker slot instead of sleeping in it for an hour.
- **No retries where a retry can't help.** `dbt_build` fails on a data test, and the same data fails the same test again. The sensor's own 12-hour timeout is its limit. The other steps retry twice, 10 minutes apart, for network hiccups.
- **GitHub Actions stays the real daily scheduler for v1** (48,000 records, through the API). Airflow is the v2 orchestrator, run locally. GitHub's free runners don't have the 2–3 GB of memory and the hour that v2 needs.

## A bug Airflow exposed: exit code 1

Airflow's `BashSensor` decides from a command's **exit code** whether to look again or fail. My first version used `1` for "not ready yet", but Python also exits with `1` when it **crashes**. A mistyped download key would have made GBIF answer 404 and the script crash. The sensor would have read that as "not ready" and waited **12 hours** before failing.

The fix:
- `--check` exits **99** for "not ready yet", **2** for a GBIF failure, and **0** when the file is ready.
- A key GBIF doesn't know (HTTP 4xx) is a failure.
- A network error or a GBIF server error (5xx) means "look again later", because those usually pass.
- Anything else crashes with exit 1, and the sensor **fails at once**.

Tests cover each case, and the DAG test checks that the sensor's "look again" code isn't 1.

## Verified runs

| run | what happened |
|---|---|
| `scheduled__2026-12-21` | Switching the DAG on made Airflow start last Monday's scheduled run straight away. It sent a **real GBIF request**: GBIF returned the same download (0011978-261214114630708), the sensor saw `SUCCEEDED`, and nothing new was downloaded. I stopped it during the BigQuery step, because it was unplanned. **Lesson: `catchup=False` still runs the most recent missed schedule once.** |
| `demo_real_snapshot` | **Every step succeeded, end to end, on the real 4.78M-record snapshot** in about 70 s: apply re-checked 0 records (nothing changed); dbt PASS=58, ERROR=0; BigQuery check: all 10 tables and records per (species, verdict) match DuckDB. |
| `demo_bad_key` | Key `9999999-…`: the sensor **failed in 1.3 s** ("GBIF answered 404"), and the 5 later steps were marked `upstream_failed` and never ran. |

## Tests

`orchestration/tests/test_dag.py` runs with Airflow's own Python: `.venv-airflow/bin/python -m pytest orchestration/tests`. Its 6 tests check:

- the DAG file loads with no import errors;
- the steps run in exactly this order;
- one run at a time, and no catchup;
- every step uses the pipeline's Python;
- the sensor uses reschedule mode, a 12-hour timeout, and look-again code 99;
- dbt failures aren't retried, and BigQuery comes after dbt;
- no secrets in the DAG file.

I also broke the DAG on purpose to check the tests notice:
- Swapping dbt and BigQuery failed 2 tests.
- Changing the sensor's code failed 1 test.

The main suite skips these tests when Airflow isn't installed, as in CI.
