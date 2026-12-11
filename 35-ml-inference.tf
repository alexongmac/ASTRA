# AWS-side prerequisites for the Inference API (ASTRA-Architecture-MLOps-A3:
# "Inference API - FastAPI · OEE anomaly score", mlops namespace).
#
# The mlflow chart (32-mlflow.tf, mlflow.yaml in ASTRA_argocd) runs with no
# serveArtifacts/artifactsOnly flag, which is the chart's default: the MLflow
# server handles tracking metadata only, and every client - including this
# API - downloads model artifacts by connecting to S3 directly with its own
# credentials, not by proxying through the server. So this pod needs its own
# read access to the ML bucket, same as the trainer (34-ml-training.tf), but
# read-only: the Inference API only ever loads a model, never writes one.

data "aws_iam_policy_document" "ml_inference_pod_identity_assume" {
  statement {
    effect  = "Allow"
    actions = ["sts:AssumeRole", "sts:TagSession"]

    principals {
      type        = "Service"
      identifiers = ["pods.eks.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "ml_inference" {
  name               = "${local.eks_name}-ml-inference-role"
  assume_role_policy = data.aws_iam_policy_document.ml_inference_pod_identity_assume.json
}

data "aws_iam_policy_document" "ml_inference_s3" {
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
# inline policies, which would leave the Inference API unable to load its
# model at the next pod restart.
resource "aws_iam_policy" "ml_inference_s3" {
  name   = "${local.eks_name}-ml-inference-s3"
  policy = data.aws_iam_policy_document.ml_inference_s3.json
}

resource "aws_iam_role_policy_attachment" "ml_inference_s3" {
  role       = aws_iam_role.ml_inference.name
  policy_arn = aws_iam_policy.ml_inference_s3.arn
}

resource "aws_eks_pod_identity_association" "ml_inference" {
  cluster_name    = aws_eks_cluster.eks.name
  namespace       = "mlops"
  service_account = "ml-inference"
  role_arn        = aws_iam_role.ml_inference.arn

  depends_on = [aws_eks_addon.pod_identity_agent]
}

output "ml_inference_role_arn" {
  value = aws_iam_role.ml_inference.arn
}
