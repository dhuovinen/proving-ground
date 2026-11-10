#!/bin/sh
set -eu
task_service_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
exec uv run --directory "$task_service_dir" server.py "$@"
