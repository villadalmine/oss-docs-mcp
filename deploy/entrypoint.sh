#!/bin/sh
# First start: get an index (pre-built release if published, else build it from git).
set -e
DB="${OSS_DOCS_DB:-${OSS_DOCS_HOME:-/data}/oss_docs.db}"
if [ ! -s "$DB" ] || [ "${OSS_DOCS_SYNC_ON_START:-0}" = "1" ]; then
  echo "[oss-docs] preparing index at $DB"
  oss-docs pull 2>/dev/null || oss-docs sync || echo "[oss-docs] WARNING: sync had errors, serving what we have"
fi
exec "$@"
