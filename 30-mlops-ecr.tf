# ECR repositories for the ML pipeline's images (ASTRA-Architecture-MLOps-A3:
# "Amazon ECR - app · trainer · inference images"). The app image already has
# its own repository in 10-ecr.tf; these two are separate because the trainer
# and inference images are built by a different GitHub Actions pipeline (the
# ML pipeline, not the application pipeline) on a different cadence.

locals {
  # Same retention shape as the app repo (10-ecr.tf): untagged images are
  # almost always a failed or superseded build, tagged images are what a
  # Training CronJob or the Inference API might still be pinned to.
  mlops_ecr_lifecycle_policy = jsonencode({
    rules = [
      {
        rulePriority = 1
        description  = "Expire untagged images after 7 days"
        selection = {
          tagStatus   = "untagged"
          countType   = "sinceImagePushed"
          countUnit   = "days"
          countNumber = 7
        }
        action = { type = "expire" }
      },
      {
        rulePriority = 2
        description  = "Keep only the last 10 tagged images"
        selection = {
          tagStatus     = "tagged"
          tagPrefixList = ["sha", "latest"]
          countType     = "imageCountMoreThan"
          countNumber   = 10
        }
        action = { type = "expire" }
      },
    ]
  })
}

resource "aws_ecr_repository" "ml_trainer" {
  name = "${local.eks_name}-ml-trainer"
  # MUTABLE, unlike the app repo (10-ecr.tf): the Training CronJob
  # (ASTRA_argocd envs/development/ml-training/cronjob.yaml) references
  # :latest and relies on Kubernetes pulling a fresh image each scheduled
  # run, rather than a GitOps commit pinning a new :<sha> tag per deploy.
  # Plain IMMUTABLE rejects every re-push of the same tag, including
  # :latest, so this pipeline would fail after its first push.
  image_tag_mutability = "MUTABLE"
  force_delete         = true

  image_scanning_configuration {
    scan_on_push = true
  }
}

resource "aws_ecr_lifecycle_policy" "ml_trainer" {
  repository = aws_ecr_repository.ml_trainer.name
  policy     = local.mlops_ecr_lifecycle_policy
}

resource "aws_ecr_repository" "ml_inference" {
  name                 = "${local.eks_name}-ml-inference"
  image_tag_mutability = "IMMUTABLE"
  force_delete         = true

  image_scanning_configuration {
    scan_on_push = true
  }
}

resource "aws_ecr_lifecycle_policy" "ml_inference" {
  repository = aws_ecr_repository.ml_inference.name
  policy     = local.mlops_ecr_lifecycle_policy
}

# IMMUTABLE like ml-inference, not MUTABLE like ml-trainer: the drift monitor
# deploys as a long-running Deployment pinned to a specific tag via a GitOps
# commit (same pattern as the Inference API), not a CronJob pulling :latest.
resource "aws_ecr_repository" "ml_drift_monitor" {
  name                 = "${local.eks_name}-ml-drift-monitor"
  image_tag_mutability = "IMMUTABLE"
  force_delete         = true

  image_scanning_configuration {
    scan_on_push = true
  }
}

resource "aws_ecr_lifecycle_policy" "ml_drift_monitor" {
  repository = aws_ecr_repository.ml_drift_monitor.name
  policy     = local.mlops_ecr_lifecycle_policy
}

output "ml_trainer_repository_url" {
  value = aws_ecr_repository.ml_trainer.repository_url
}

output "ml_inference_repository_url" {
  value = aws_ecr_repository.ml_inference.repository_url
}

output "ml_drift_monitor_repository_url" {
  value = aws_ecr_repository.ml_drift_monitor.repository_url
}
