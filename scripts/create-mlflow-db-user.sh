#!/usr/bin/env bash
# Create MLflow's least-privilege MySQL account (astra_mlflow) and its
# mlflow_db database, and store the login in Secrets Manager. Development
# only.
#
# MLflow's backend store (run/experiment metadata) lives in its own database
# on the existing RDS instance, under its own user - never the master user,
# and never astradb (the app's database). See 32-mlflow.tf for why there is
# no clone account here, unlike astra_app's rotation scheme.
#
# Prerequisites
#   1. terraform apply has created the secret (32-mlflow.tf).
#   2. kubectl points at the development cluster.
#   3. In another terminal, the database is reachable on localhost:3306:
#        kubectl port-forward -n mysql pod/rds-proxy 3306:3306
#   4. `npm ci` has been run in app/.
#
# Safe to run again: it generates a new password, resets the account and
# overwrites the secret. Nothing secret is printed or written outside a
# temporary file that is deleted on exit. MLflow loses its current login at
# that moment and needs External Secrets + a pod restart to pick up the new
# one, so run it at a quiet time.
#
# Usage: scripts/create-mlflow-db-user.sh
set -euo pipefail

CLUSTER="astra-eks-development-cluster"
DB_IDENTIFIER="astra-mysql-db"
MLFLOW_SECRET="astra-eks-development-mlflow-db-credentials"
MLFLOW_USER="astra_mlflow"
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
MLFLOW_PASSWORD="$(openssl rand -base64 48 | tr -dc 'A-Za-z0-9' | head -c 40)"
export MLFLOW_PASSWORD

echo "==> Creating mlflow_db and $MLFLOW_USER with rights scoped to it"
(cd app && npx --no-install tsx scripts/create-mlflow-db-user.mts)

echo "==> Storing the login in Secrets Manager ($MLFLOW_SECRET)"
python3 - "$MLFLOW_USER" > "$TMP/mlflow-secret.json" <<'PY'
import json, os, sys
print(json.dumps({"username": sys.argv[1], "password": os.environ["MLFLOW_PASSWORD"]}))
PY
aws secretsmanager put-secret-value --secret-id "$MLFLOW_SECRET" \
  --secret-string "file://$TMP/mlflow-secret.json" --query VersionId --output text > /dev/null
rm -f "$TMP/mlflow-secret.json"

echo "==> Done. $MLFLOW_USER's login is stored in $MLFLOW_SECRET."
