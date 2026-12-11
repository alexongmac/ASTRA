"""Nightly OEE anomaly-detection trainer.

Reads every oee_summaries row from the read-only astra_ml_reader MySQL login,
fits an IsolationForest on the per-run OEE metrics, and logs the run plus the
registered model to MLflow. Also uploads the exact feature rows it trained on
to the ML bucket as a parquet file - the drift monitor
(ml/drift-monitor/monitor.py) downloads the latest one as its reference
distribution, since MLflow's own log_input only stores a schema/row-count
digest, never the row values themselves.

Run by the Training CronJob (ASTRA_argocd repo,
envs/development/ml-training/cronjob.yaml) on a nightly schedule; also
runnable by hand for local iteration.

Environment:
  DATABASE_URL         astra_ml_reader connection string (mysql+pymysql://...)
  MLFLOW_TRACKING_URI  MLflow server, e.g. http://mlflow.mlops.svc:80
  MLFLOW_EXPERIMENT    experiment name (default: oee-anomaly-detection)
  MIN_TRAINING_ROWS    refuse to train below this many rows (default: 200)
  ML_BUCKET            S3 bucket to upload the training set parquet to
"""

import io
import os
import sys

import boto3
import mlflow
import mlflow.sklearn
import pandas as pd
from sklearn.ensemble import IsolationForest
from sqlalchemy import create_engine

# These are the only oee_summaries columns the model trains on. Identifiers
# (id, v, ts, runId, machine, product) are not features: an anomaly score
# should depend on how a run performed, not on which run or machine it was.
FEATURE_COLUMNS = [
    "availability",
    "performance",
    "quality",
    "oee",
    "elapsed_s",
    "downtime_s",
    "setup_s",
    "runtime_s",
    "planned_time_min",
    "ideal_cycle_s",
]

REGISTERED_MODEL_NAME = "oee-anomaly-detector"


def load_training_data(database_url: str) -> pd.DataFrame:
    engine = create_engine(database_url)
    # oee_summaries can hold a run with every feature column null (a row
    # written before the summary was computed) - excluding rows missing ANY
    # feature keeps the model's input complete, at the cost of training on
    # fewer rows than the table holds.
    query = f"SELECT {', '.join(FEATURE_COLUMNS)} FROM oee_summaries"
    df = pd.read_sql(query, engine)
    return df.dropna(subset=FEATURE_COLUMNS)


def upload_training_set(features: pd.DataFrame, bucket: str, run_id: str) -> str:
    """Uploads the exact rows this run trained on to S3 as parquet, and
    updates a stable 'latest' pointer alongside the dated copy, so the drift
    monitor always has one unambiguous key to read without listing the
    bucket or parsing run IDs out of key names."""
    buf = io.BytesIO()
    features.to_parquet(buf, index=False)
    buf.seek(0)
    body = buf.getvalue()

    s3 = boto3.client("s3")
    dated_key = f"training-sets/{run_id}.parquet"
    latest_key = "training-sets/latest.parquet"
    s3.put_object(Bucket=bucket, Key=dated_key, Body=body)
    s3.put_object(Bucket=bucket, Key=latest_key, Body=body)
    return f"s3://{bucket}/{dated_key}"


def main() -> None:
    database_url = os.environ["DATABASE_URL"]
    tracking_uri = os.environ["MLFLOW_TRACKING_URI"]
    experiment = os.environ.get("MLFLOW_EXPERIMENT", "oee-anomaly-detection")
    min_rows = int(os.environ.get("MIN_TRAINING_ROWS", "200"))
    ml_bucket = os.environ["ML_BUCKET"]

    mlflow.set_tracking_uri(tracking_uri)
    mlflow.set_experiment(experiment)

    print(f"Loading training data from oee_summaries...")
    df = load_training_data(database_url)
    print(f"Loaded {len(df)} complete rows (of columns {FEATURE_COLUMNS}).")

    if len(df) < min_rows:
        print(
            f"Only {len(df)} complete rows available, need at least {min_rows}. "
            "Skipping this run rather than registering a model trained on too little data.",
            file=sys.stderr,
        )
        sys.exit(1)

    # Integer columns with no missing values at training time (dropna above)
    # are still cast to float64: at inference time a row CAN have a null
    # feature, and MLflow's schema enforcement rejects an int column that
    # receives a float (from encoding a missing value) unless the schema
    # already declared it as float. See the "Handling Integers With Missing
    # Values" note in MLflow's model signature docs.
    features = df[FEATURE_COLUMNS].astype("float64")

    with mlflow.start_run() as run:
        n_estimators = 200
        contamination = 0.05

        model = IsolationForest(
            n_estimators=n_estimators,
            contamination=contamination,
            random_state=42,
        )
        model.fit(features)
        scores = model.decision_function(features)
        predictions = model.predict(features)
        anomaly_rate = float((predictions == -1).mean())

        mlflow.log_param("n_estimators", n_estimators)
        mlflow.log_param("contamination", contamination)
        mlflow.log_param("feature_columns", ",".join(FEATURE_COLUMNS))
        mlflow.log_metric("training_rows", len(features))
        mlflow.log_metric("mean_anomaly_score", float(scores.mean()))
        mlflow.log_metric("anomaly_rate", anomaly_rate)

        signature = mlflow.models.infer_signature(features, predictions)
        mlflow.sklearn.log_model(
            sk_model=model,
            name="model",
            signature=signature,
            input_example=features.head(3),
            registered_model_name=REGISTERED_MODEL_NAME,
            # IsolationForest is a forest of sklearn.tree._tree.Tree objects.
            # Trusting this one type (and no other) lets MLflow's skops
            # serializer load it back without needing trusted=[...] again at
            # every read - safe here because this process is the one that
            # just created the tree, not an untrusted file from elsewhere.
            skops_trusted_types=["sklearn.tree._tree.Tree"],
        )

        training_set_uri = upload_training_set(features, ml_bucket, run.info.run_id)
        mlflow.log_param("training_set_uri", training_set_uri)

        print(
            f"Run {run.info.run_id}: trained on {len(features)} rows, "
            f"anomaly_rate={anomaly_rate:.4f}, registered as "
            f"'{REGISTERED_MODEL_NAME}', training set uploaded to "
            f"{training_set_uri}."
        )


if __name__ == "__main__":
    main()
