#!/usr/bin/env bash
# Stage 12: start Airflow on this computer only (http://localhost:8081).
#
#   orchestration/run_local.sh            # scheduler + web UI + everything, in one process
#   orchestration/run_local.sh dags list  # or any other airflow command
#
# Stop it with Ctrl-C in its window (that stops all its parts together).
#
# Airflow keeps its own small database and logs in .airflow/ (gitignored).
# Local-only setup: the web UI listens on 127.0.0.1 and lets you in without
# a login. Never expose it like this on a shared machine or a server.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
export AIRFLOW_HOME="$ROOT/.airflow"
export AIRFLOW__CORE__DAGS_FOLDER="$ROOT/orchestration/dags"
export AIRFLOW__CORE__LOAD_EXAMPLES=False
export AIRFLOW__API__HOST=127.0.0.1
export AIRFLOW__API__PORT=8081            # 8080 is often taken (Docker uses it)
export AIRFLOW__CORE__SIMPLE_AUTH_MANAGER_ALL_ADMINS=True
export AIRFLOW__CORE__DAGS_ARE_PAUSED_AT_CREATION=True   # nothing runs until you switch it on
export AIRFLOW__DAG_PROCESSOR__REFRESH_INTERVAL=30
export NO_PROXY="*"                                       # macOS: avoids a known fork crash
export OBJC_DISABLE_INITIALIZE_FORK_SAFETY=YES
AIRFLOW="$ROOT/.venv-airflow/bin/airflow"
export PATH="$ROOT/.venv-airflow/bin:$PATH"   # standalone starts its parts as `airflow ...`
if [ ! -x "$AIRFLOW" ]; then
  echo "Airflow isn't installed. See docs/stage12_airflow.md (Setup)." >&2
  exit 1
fi
if [ $# -eq 0 ]; then exec "$AIRFLOW" standalone; else exec "$AIRFLOW" "$@"; fi
