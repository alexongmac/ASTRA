"""OEE data-drift monitor.

Recomputes an Evidently data-drift report on a timer, comparing the training
set the current registered model was trained on (reference, from S3) against
recent oee_summaries rows (current, from RDS), and exposes the result as
Prometheus gauges at /metrics for kube-prometheus-stack to scrape - matching
the diagram's "Drift monitor - Evidently -> /metrics" box.

The reference distribution is the latest training-sets/*.parquet upload from
ml/trainer/train.py, not something this service queries or recomputes
itself: MLflow's own log_input only stores a schema/row-count digest, never
the row values, so the trainer uploads the real rows separately and this
service just downloads them.

Environment:
  DATABASE_URL        astra_ml_reader connection string (mysql+pymysql://...)
  ML_BUCKET            S3 bucket holding training-sets/latest.parquet
  DRIFT_WINDOW_HOURS   how far back "current" data reaches (default: 24)
  REFRESH_INTERVAL_S   how often to recompute the report (default: 3600)
  MIN_CURRENT_ROWS     skip a cycle below this many current rows (default: 30)
"""

import io
import logging
import os
import threading
import time
from contextlib import asynccontextmanager

import boto3
import pandas as pd
from evidently import Report
from evidently.presets import DataDriftPreset
from fastapi import FastAPI, Response
from prometheus_client import CONTENT_TYPE_LATEST, Gauge, generate_latest
from sqlalchemy import create_engine

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("drift-monitor")

# Same feature set ml/trainer/train.py trains on - kept in sync by hand since
# this service has no shared package with the trainer to import it from, and
# the reference parquet file's own columns are the real source of truth for
# what "current" must match at report time.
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

drift_share_gauge = Gauge(
    "astra_oee_drift_share",
    "Fraction of OEE features flagged as drifted in the most recent comparison",
)
drift_detected_gauge = Gauge(
    "astra_oee_drift_detected",
    "1 if drift_share crossed the DataDriftPreset's default threshold, else 0",
)
feature_drift_pvalue_gauge = Gauge(
    "astra_oee_feature_drift_pvalue",
    "Per-feature drift test p-value (lower means more drifted)",
    ["feature"],
)
reference_rows_gauge = Gauge("astra_oee_reference_rows", "Row count of the reference (training) dataset")
current_rows_gauge = Gauge("astra_oee_current_rows", "Row count of the current (recent) dataset")
last_run_timestamp_gauge = Gauge("astra_oee_drift_last_run_timestamp", "Unix timestamp of the last successful run")
last_run_error_gauge = Gauge("astra_oee_drift_last_run_error", "1 if the most recent cycle failed, else 0")


def load_reference_data(bucket: str) -> pd.DataFrame:
    s3 = boto3.client("s3")
    obj = s3.get_object(Bucket=bucket, Key="training-sets/latest.parquet")
    return pd.read_parquet(io.BytesIO(obj["Body"].read()))


def load_current_data(database_url: str, window_hours: int) -> pd.DataFrame:
    engine = create_engine(database_url)
    query = (
        f"SELECT {', '.join(FEATURE_COLUMNS)} FROM oee_summaries "
        f"WHERE ts >= NOW() - INTERVAL {window_hours} HOUR"
    )
    df = pd.read_sql(query, engine)
    return df.dropna(subset=FEATURE_COLUMNS)


def compute_drift(reference: pd.DataFrame, current: pd.DataFrame) -> dict:
    """Runs Evidently's DataDriftPreset and returns a plain dict:
    {"drift_share": float, "drift_detected": bool, "feature_pvalues": {col: p}}.
    Kept separate from run_cycle so it can be unit-tested without S3/RDS."""
    report = Report([DataDriftPreset()])
    snapshot = report.run(current_data=current[FEATURE_COLUMNS], reference_data=reference[FEATURE_COLUMNS])
    result = snapshot.dict()

    drift_share = None
    feature_pvalues = {}
    for metric in result["metrics"]:
        config = metric.get("config", {})
        metric_type = config.get("type", "")
        if metric_type == "evidently:metric_v2:DriftedColumnsCount":
            drift_share = metric["value"]["share"]
        elif metric_type == "evidently:metric_v2:ValueDrift":
            column = config.get("column")
            if column:
                feature_pvalues[column] = metric["value"]

    if drift_share is None:
        raise RuntimeError(f"DriftedColumnsCount metric not found in report output: {result}")

    # DataDriftPreset's own default: a dataset is "drifted" when at least
    # half its columns individually drift (DriftedColumnsCount's
    # drift_share=0.5 default, visible in the metric_name in compute_drift's
    # raw output) - not a threshold this service invents.
    return {
        "drift_share": drift_share,
        "drift_detected": drift_share >= 0.5,
        "feature_pvalues": feature_pvalues,
    }


def run_cycle() -> None:
    database_url = os.environ["DATABASE_URL"]
    ml_bucket = os.environ["ML_BUCKET"]
    window_hours = int(os.environ.get("DRIFT_WINDOW_HOURS", "24"))
    min_current_rows = int(os.environ.get("MIN_CURRENT_ROWS", "30"))

    reference = load_reference_data(ml_bucket)
    current = load_current_data(database_url, window_hours)
    reference_rows_gauge.set(len(reference))
    current_rows_gauge.set(len(current))

    if len(current) < min_current_rows:
        logger.info(
            "Only %d current rows in the last %dh (need %d) - skipping this cycle.",
            len(current),
            window_hours,
            min_current_rows,
        )
        return

    result = compute_drift(reference, current)
    drift_share_gauge.set(result["drift_share"])
    drift_detected_gauge.set(1 if result["drift_detected"] else 0)
    for column, pvalue in result["feature_pvalues"].items():
        feature_drift_pvalue_gauge.labels(feature=column).set(pvalue)

    logger.info(
        "Drift cycle complete: share=%.3f detected=%s (reference=%d rows, current=%d rows)",
        result["drift_share"],
        result["drift_detected"],
        len(reference),
        len(current),
    )


def run_loop() -> None:
    refresh_interval = int(os.environ.get("REFRESH_INTERVAL_S", "3600"))
    while True:
        try:
            run_cycle()
            last_run_error_gauge.set(0)
        except Exception:
            logger.exception("Drift cycle failed")
            last_run_error_gauge.set(1)
        else:
            last_run_timestamp_gauge.set(time.time())
        time.sleep(refresh_interval)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # A daemon thread, not asyncio: Report.run and pd.read_sql are both
    # blocking, synchronous calls, and this service has exactly one thing to
    # do on a timer - a bare thread is simpler than wiring an async executor
    # around synchronous libraries for no real benefit.
    thread = threading.Thread(target=run_loop, daemon=True)
    thread.start()
    yield


app = FastAPI(title="ASTRA OEE Drift Monitor", lifespan=lifespan)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/metrics")
def metrics():
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)
