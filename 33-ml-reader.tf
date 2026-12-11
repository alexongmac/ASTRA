# Read-only MySQL credentials for the ML Training CronJob
# (ASTRA-Architecture-MLOps-A3: "Training CronJob - nightly retrain ·
# evaluate", mlops namespace). The trainer reads oee_summaries to build its
# feature table; it never writes to astradb and needs no rights beyond
# SELECT, so it gets its own account rather than reusing astra_app's
# read/write rights or the MLflow backend-store login.
#
# Same shape as astra_app (28-db-app-user.tf) and astra_mlflow
# (32-mlflow.tf): this file creates only the empty secret, and
# scripts/create-ml-reader-user.sh creates the astra_ml_reader MySQL user and
# fills the secret, so the password never appears in Terraform state or Git.

resource "aws_secretsmanager_secret" "ml_reader_credentials" {
  name        = "${local.eks_name}-ml-reader-credentials"
  description = "Login for the astra_ml_reader MySQL user (SELECT-only, oee_summaries and machine_events). JSON with username and password. Set by scripts/create-ml-reader-user.sh."
  # A pointer to a login that can be regenerated, so no recovery window: a
  # 30-day pending deletion would block recreating it after a destroy.
  recovery_window_in_days = 0
}

output "ml_reader_credentials_secret_name" {
  description = "Secrets Manager secret holding the astra_ml_reader MySQL login"
  value       = aws_secretsmanager_secret.ml_reader_credentials.name
}
