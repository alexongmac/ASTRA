# MLflow (ASTRA-Architecture-MLOps-A3: "MLflow - tracking · model registry",
# mlops namespace). Same arrangement as Loki (14-loki-s3.tf): EKS Pod
# Identity, bound to the service account the chart creates, granting access
# to only the ML bucket (31-mlops-s3.tf) it uses as its artifact store.
#
# MLflow's backend store (run/experiment metadata, as opposed to the S3
# artifact store above) is the existing RDS MySQL instance (21-rds-mysql.tf),
# in its own mlflow_db database under its own least-privilege user - same
# shape as astra_app (28-db-app-user.tf): this file creates only the empty
# secret, and scripts/create-mlflow-db-user.sh creates the database, the user
# and fills the secret, so the password never appears in Terraform state or
# Git. No dual-account rotation here (unlike astra_app) - MLflow tracking is
# not a zero-downtime-critical path, so a single account rotated by hand (or
# later, a simple single-account Secrets Manager rotation) is enough.
#
# MLflow itself - the Helm chart, its deployment, the mlops namespace - is
# installed from the ASTRA_argocd repo, not from this infra repo or Terraform
# helm_release. The IAM role, policy and pod-identity association below are
# the AWS-side prerequisite: whichever chart installs MLflow just needs its
# service account to match this association's service_account/namespace for
# Pod Identity to grant it these permissions.

data "aws_iam_policy_document" "mlflow_pod_identity_assume" {
  statement {
    effect  = "Allow"
    actions = ["sts:AssumeRole", "sts:TagSession"]

    principals {
      type        = "Service"
      identifiers = ["pods.eks.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "mlflow" {
  name               = "${local.eks_name}-mlflow-role"
  assume_role_policy = data.aws_iam_policy_document.mlflow_pod_identity_assume.json
}

data "aws_iam_policy_document" "mlflow_s3" {
  statement {
    effect = "Allow"
    actions = [
      "s3:PutObject",
      "s3:GetObject",
      "s3:DeleteObject",
      "s3:ListBucket",
    ]
    resources = [
      aws_s3_bucket.ml.arn,
      "${aws_s3_bucket.ml.arn}/*",
    ]
  }
}

# A customer-managed policy rather than an inline one: it can carry the
# project tags, and the shared sandbox's daily sweep strips untaggable
# inline policies, which would leave MLflow unable to read or write
# artifacts.
resource "aws_iam_policy" "mlflow_s3" {
  name   = "${local.eks_name}-mlflow-s3"
  policy = data.aws_iam_policy_document.mlflow_s3.json
}

resource "aws_iam_role_policy_attachment" "mlflow_s3" {
  role       = aws_iam_role.mlflow.name
  policy_arn = aws_iam_policy.mlflow_s3.arn
}

resource "aws_eks_pod_identity_association" "mlflow" {
  cluster_name    = aws_eks_cluster.eks.name
  namespace       = "mlops"
  service_account = "mlflow"
  role_arn        = aws_iam_role.mlflow.arn

  depends_on = [aws_eks_addon.pod_identity_agent]
}

# Empty on purpose: scripts/create-mlflow-db-user.sh creates the mlflow_db
# database and the astra_mlflow MySQL user, then fills this secret. External
# Secrets (26-external-secrets.tf) reads it and builds MLflow's
# --backend-store-uri from it.
resource "aws_secretsmanager_secret" "mlflow_db_credentials" {
  name        = "${local.eks_name}-mlflow-db-credentials"
  description = "Login for the astra_mlflow MySQL user (mlflow_db). JSON with username and password. Set by scripts/create-mlflow-db-user.sh."
  # A pointer to a login that can be regenerated, so no recovery window: a
  # 30-day pending deletion would block recreating it after a destroy.
  recovery_window_in_days = 0
}

output "mlflow_role_arn" {
  value = aws_iam_role.mlflow.arn
}

output "mlflow_db_credentials_secret_name" {
  description = "Secrets Manager secret holding the astra_mlflow MySQL login"
  value       = aws_secretsmanager_secret.mlflow_db_credentials.name
}
