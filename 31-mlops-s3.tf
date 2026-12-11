# ML bucket (ASTRA-Architecture-MLOps-A3: "Amazon S3 · ML bucket - training
# sets, MLflow artifacts - survives the daily 6am teardown"). Same shape as
# the Loki bucket in 14-loki-s3.tf: private, versioned, encrypted, with a
# lifecycle rule - but trainer datasets and model artifacts are the asset the
# whole mlops namespace exists to produce, so nothing here expires by default.
# (Loki's bucket discards logs after 14 days on purpose; this one does not.)

resource "aws_s3_bucket" "ml" {
  bucket        = "${local.eks_name}-ml"
  force_destroy = true
}

resource "aws_s3_bucket_public_access_block" "ml" {
  bucket = aws_s3_bucket.ml.id

  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_versioning" "ml" {
  bucket = aws_s3_bucket.ml.id

  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "ml" {
  bucket = aws_s3_bucket.ml.id

  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "aws:kms"
    }
    bucket_key_enabled = true
  }
}

# Only old, superseded object VERSIONS are cleaned up - every current object
# (the latest training set, the latest model artifact) is kept indefinitely.
# Without this, every MLflow run's artifacts pile up as noncurrent versions
# forever once something overwrites the same key.
resource "aws_s3_bucket_lifecycle_configuration" "ml" {
  bucket = aws_s3_bucket.ml.id

  rule {
    id     = "expire-old-versions"
    status = "Enabled"

    filter {}

    noncurrent_version_expiration {
      noncurrent_days = 90
    }

    abort_incomplete_multipart_upload {
      days_after_initiation = 7
    }
  }
}

output "ml_bucket_name" {
  value = aws_s3_bucket.ml.bucket
}
