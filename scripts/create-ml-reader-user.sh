#!/usr/bin/env bash
# Create the ML Training CronJob's read-only MySQL account (astra_ml_reader)
# and store its login in Secrets Manager. Development only.
#
# SELECT-only on oee_summaries and machine_events - the trainer never writes
# to astradb and never needs any other table. See 33-ml-reader.tf.
#
# Prerequisites
#   1. terraform apply has created the secret (33-ml-reader.tf).
#   2. kubectl points at the development cluster.
#   3. In another terminal, the database is reachable on localhost:3306:
#        kubectl port-forward -n mysql pod/rds-proxy 3306:3306
#   4. `npm ci` has been run in app/.
#
# Safe to run again: it generates a new password, resets the account and
# overwrites the secret. Nothing secret is printed or written outside a
# temporary file that is deleted on exit. The Training CronJob loses its
# current login at that moment and needs External Secrets to pick up the new
# one (up to its refresh interval) before the next run, so run it at a quiet
# time.
#
# Usage: scripts/create-ml-reader-user.sh
set -euo pipefail

CLUSTER="astra-eks-development-cluster"
DB_IDENTIFIER="astra-mysql-db"
ML_READER_SECRET="astra-eks-development-ml-reader-credentials"
ML_READER_USER="astra_ml_reader"
PORT=3306

cd "$(dirname "$0")/.."

context="$(kubectl config current-context)"
case "$context" in
  *"cluster/$CLUSTER") ;;
  *) echo "Refusing to run: kubectl context is '$context', expected the development cluster ($CLUSTER)." >&2; exit 1 ;;
esac

if ! nc -z 127.0.0.1 "$PORT" 2>/dev/null; then
  echo "Nothing is listening on localhost:$PORT." >&2
  echo "In another terminal run: kubectl port-forward -n mysql pod/rds-proxy $PORT:$PORT" >&2
  exit 1
fi

umask 077
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

echo "==> Reading the master login from the RDS-managed secret"
master_arn="$(aws rds describe-db-instances --db-instance-identifier "$DB_IDENTIFIER" \
  --query 'DBInstances[0].MasterUserSecret.SecretArn' --output text)"
aws secretsmanager get-secret-value --secret-id "$master_arn" --query SecretString --output text > "$TMP/master.json"

# Build the connection URL for the master user (password percent-encoded) and
# keep it in this process's environment only.
ADMIN_DATABASE_URL="$(python3 - "$TMP/master.json" <<'PY'
import json, sys, urllib.parse
s = json.load(open(sys.argv[1]))
print("mysql://%s:%s@127.0.0.1:3306/astradb" % (
    urllib.parse.quote(s["username"], safe=""), urllib.parse.quote(s["password"], safe="")))
PY
)"
export ADMIN_DATABASE_URL
rm -f "$TMP/master.json"

# 48 random bytes -> more than 40 letters and digits. No punctuation, so the
# password needs no escaping in a URL.
ML_READER_PASSWORD="$(openssl rand -base64 48 | tr -dc 'A-Za-z0-9' | head -c 40)"
export ML_READER_PASSWORD

echo "==> Creating $ML_READER_USER with SELECT-only rights on oee_summaries and machine_events"
(cd app && npx --no-install tsx scripts/create-ml-reader-user.mts)

echo "==> Storing the login in Secrets Manager ($ML_READER_SECRET)"
python3 - "$ML_READER_USER" > "$TMP/ml-reader-secret.json" <<'PY'
import json, os, sys
print(json.dumps({"username": sys.argv[1], "password": os.environ["ML_READER_PASSWORD"]}))
PY
aws secretsmanager put-secret-value --secret-id "$ML_READER_SECRET" \
  --secret-string "file://$TMP/ml-reader-secret.json" --query VersionId --output text > /dev/null
rm -f "$TMP/ml-reader-secret.json"

echo "==> Done. $ML_READER_USER's login is stored in $ML_READER_SECRET."
