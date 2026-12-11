# AWS-side prerequisites for the Drift Monitor (ASTRA-Architecture-MLOps-A3:
# "Drift monitor - Evidently -> /metrics", mlops namespace).
#
# Reads two things: the latest training-set parquet from S3 (its reference
# distribution - see ml/trainer/train.py's upload_training_set, which is
# what this role grants) and recent oee_summaries rows from RDS (via the
# existing astra_ml_reader login, 33-ml-reader.tf - reused as-is rather than
# minting a third identical read-only MySQL user, since the access pattern
# is exactly the same as the Training CronJob's).

data "aws_iam_policy_document" "ml_drift_monitor_pod_identity_assume" {
  statement {
    effect  = "Allow"
    actions = ["sts:AssumeRole", "sts:TagSession"]

    principals {
      type        = "Service"
      identifiers = ["pods.eks.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "ml_drift_monitor" {
  name               = "${local.eks_name}-ml-drift-monitor-role"
  assume_role_policy = data.aws_iam_policy_document.ml_drift_monitor_pod_identity_assume.json
}

data "aws_iam_policy_document" "ml_drift_monitor_s3" {
  statement {
    effect = "Allow"
    actions = [
      "s3:GetObject",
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
# inline policies, which would leave the drift monitor unable to read its
# reference dataset.
resource "aws_iam_policy" "ml_drift_monitor_s3" {
  name   = "${local.eks_name}-ml-drift-monitor-s3"
  policy = data.aws_iam_policy_document.ml_drift_monitor_s3.json
}

resource "aws_iam_role_policy_attachment" "ml_drift_monitor_s3" {
  role       = aws_iam_role.ml_drift_monitor.name
  policy_arn = aws_iam_policy.ml_drift_monitor_s3.arn
}

resource "aws_eks_pod_identity_association" "ml_drift_monitor" {
  cluster_name    = aws_eks_cluster.eks.name
  namespace       = "mlops"
  service_account = "ml-drift-monitor"
  role_arn        = aws_iam_role.ml_drift_monitor.arn

  depends_on = [aws_eks_addon.pod_identity_agent]
}

output "ml_drift_monitor_role_arn" {
  value = aws_iam_role.ml_drift_monitor.arn
}
