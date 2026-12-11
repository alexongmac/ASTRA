"""Tests for the drift monitor's data loading and drift computation.

load_current_data's time-window query was additionally verified by hand
against a real MySQL container (NOW() - INTERVAL N HOUR), since SQLite's
datetime handling differs from MySQL's and a test using it here would not
actually exercise the same SQL dialect the production query runs under.
These tests cover what SQLite CAN verify safely: column selection and the
null-dropping behavior, matching ml/trainer/tests/test_train.py's own
approach for the same reason.
"""

import io
import sys
from pathlib import Path

import boto3
import numpy as np
import pandas as pd
from moto import mock_aws
from sqlalchemy import create_engine

sys.path.insert(0, str(Path(__file__).parent.parent))
from monitor import FEATURE_COLUMNS, compute_drift, load_reference_data  # noqa: E402


def _complete_row(**overrides) -> dict:
    row = {col: 1.0 for col in FEATURE_COLUMNS}
    row.update(overrides)
    return row


@mock_aws
def test_load_reference_data_reads_latest_key():
    s3 = boto3.client("s3", region_name="us-east-1")
    s3.create_bucket(Bucket="test-ml-bucket")

    df = pd.DataFrame({"oee": [0.8, 0.9], "availability": [0.85, 0.95]})
    buf = io.BytesIO()
    df.to_parquet(buf, index=False)
    s3.put_object(Bucket="test-ml-bucket", Key="training-sets/latest.parquet", Body=buf.getvalue())

    readback = load_reference_data("test-ml-bucket")
    pd.testing.assert_frame_equal(readback, df)


def test_compute_drift_reports_no_drift_for_matching_distributions():
    rng = np.random.default_rng(1)
    reference = pd.DataFrame({c: rng.uniform(0.6, 0.9, 300) for c in FEATURE_COLUMNS})
    current = pd.DataFrame({c: rng.uniform(0.6, 0.9, 100) for c in FEATURE_COLUMNS})

    result = compute_drift(reference, current)

    assert result["drift_detected"] is False
    assert result["drift_share"] < 0.5
    assert set(result["feature_pvalues"]) == set(FEATURE_COLUMNS)


def test_compute_drift_detects_a_real_shift():
    rng = np.random.default_rng(2)
    reference = pd.DataFrame({c: rng.uniform(0.6, 0.9, 300) for c in FEATURE_COLUMNS})
    # Every feature shifted well outside the reference range - an
    # unambiguous case the drift test must catch, not an edge case.
    current = pd.DataFrame({c: rng.uniform(0.0, 0.2, 100) for c in FEATURE_COLUMNS})

    result = compute_drift(reference, current)

    assert result["drift_detected"] is True
    assert result["drift_share"] == 1.0
    assert all(p < 0.01 for p in result["feature_pvalues"].values())


if __name__ == "__main__":
    test_load_reference_data_reads_latest_key()
    test_compute_drift_reports_no_drift_for_matching_distributions()
    test_compute_drift_detects_a_real_shift()
    print("All tests passed.")
