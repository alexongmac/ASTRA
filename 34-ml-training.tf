# AWS-side prerequisites for the Training CronJob (ASTRA-Architecture-MLOps-A3:
# "Training CronJob - nightly retrain · evaluate", mlops namespace). The
# CronJob itself is defined in the ASTRA_argocd repo, not here; this file is
# the EKS Pod Identity association its service account needs to reach S3 -
# for reading training-set exports and any checkpoint artifacts in the ML
# bucket (31-mlops-s3.tf) that aren't MLflow-tracked run artifacts.
#
# The CronJob's read access to RDS (oee_summaries, machine_events) comes from
# the astra_ml_reader MySQL login (33-ml-reader.tf), synced into the cluster
# by External Secrets - not from this role, since RDS access isn't an AWS IAM
# concern the way S3 is.

data "aws_iam_policy_document" "ml_training_pod_identity_assume" {
  statement {
    effect  = "Allow"
    actions = ["sts:AssumeRole", "sts:TagSession"]

    principals {
      type        = "Service"
      identifiers = ["pods.eks.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "ml_training" {
  name               = "${local.eks_name}-ml-training-role"
  assume_role_policy = data.aws_iam_policy_document.ml_training_pod_identity_assume.json
}

data "aws_iam_policy_document" "ml_training_s3" {
  statement {
    effect = "Allow"
    actions = [
      "s3:PutObject",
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
# inline policies, which would leave the trainer unable to read or write to
# the ML bucket.
resource "aws_iam_policy" "ml_training_s3" {
  name   = "${local.eks_name}-ml-training-s3"
  policy = data.aws_iam_policy_document.ml_training_s3.json
}

resource "aws_iam_role_policy_attachment" "ml_training_s3" {
  role       = aws_iam_role.ml_training.name
  policy_arn = aws_iam_policy.ml_training_s3.arn
}

resource "aws_eks_pod_identity_association" "ml_training" {
  cluster_name    = aws_eks_cluster.eks.name
  namespace       = "mlops"
  service_account = "ml-training"
  role_arn        = aws_iam_role.ml_training.arn

  depends_on = [aws_eks_addon.pod_identity_agent]
}

output "ml_training_role_arn" {
  value = aws_iam_role.ml_training.arn
}
