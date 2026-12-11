"""Tests for the trainer's data-loading logic.

Runs against a real in-memory SQLite database (not a mock) so the test
exercises the actual SQL query in train.load_training_data, the same way
this was manually verified against a real MySQL container before the
Training CronJob was wired up. SQLite stands in for MySQL here only because
it needs no server process; the query itself is plain SQL with no
MySQL-specific syntax.
"""

import io
import sys
from pathlib import Path

import boto3
import pandas as pd
from moto import mock_aws
from sqlalchemy import create_engine

sys.path.insert(0, str(Path(__file__).parent.parent))
from train import FEATURE_COLUMNS, load_training_data, upload_training_set  # noqa: E402


def _make_engine_with_rows(rows: list[dict]) -> str:
    db_path = f"sqlite:///file:test_{id(rows)}?mode=memory&cache=shared&uri=true"
    engine = create_engine(db_path)
    pd.DataFrame(rows).to_sql("oee_summaries", engine, if_exists="replace", index=False)
    return db_path


def _complete_row(**overrides) -> dict:
    row = {col: 1.0 for col in FEATURE_COLUMNS}
    row.update(overrides)
    return row


def test_load_training_data_returns_only_feature_columns():
    url = _make_engine_with_rows([_complete_row(oee=0.8), _complete_row(oee=0.9)])
    df = load_training_data(url)
    assert list(df.columns) == FEATURE_COLUMNS
    assert len(df) == 2


def test_load_training_data_drops_rows_missing_any_feature():
    rows = [
        _complete_row(oee=0.8),
        # availability missing: this row must be dropped entirely, not
        # imputed - training on a guessed value would silently bias the
        # model toward whatever the fill strategy picked.
        {**_complete_row(oee=0.5), "availability": None},
        _complete_row(oee=0.95),
    ]
    url = _make_engine_with_rows(rows)
    df = load_training_data(url)
    assert len(df) == 2
    assert df["oee"].tolist() == [0.8, 0.95]


def test_load_training_data_empty_table_returns_empty_frame():
    url = _make_engine_with_rows([_complete_row()])
    # Overwrite with a table that has the right columns but zero rows.
    engine = create_engine(url)
    pd.DataFrame(columns=FEATURE_COLUMNS).to_sql("oee_summaries", engine, if_exists="replace", index=False)
    df = load_training_data(url)
    assert len(df) == 0
    assert list(df.columns) == FEATURE_COLUMNS


@mock_aws
def test_upload_training_set_writes_dated_and_latest_keys():
    s3 = boto3.client("s3", region_name="us-east-1")
    s3.create_bucket(Bucket="test-ml-bucket")

    df = pd.DataFrame({"oee": [0.8, 0.9], "availability": [0.85, 0.95]})
    uri = upload_training_set(df, "test-ml-bucket", "run123")

    assert uri == "s3://test-ml-bucket/training-sets/run123.parquet"
    for key in ["training-sets/run123.parquet", "training-sets/latest.parquet"]:
        obj = s3.get_object(Bucket="test-ml-bucket", Key=key)
        readback = pd.read_parquet(io.BytesIO(obj["Body"].read()))
        pd.testing.assert_frame_equal(readback, df)


@mock_aws
def test_upload_training_set_latest_overwrites_previous_run():
    s3 = boto3.client("s3", region_name="us-east-1")
    s3.create_bucket(Bucket="test-ml-bucket")

    upload_training_set(pd.DataFrame({"oee": [0.1]}), "test-ml-bucket", "run1")
    upload_training_set(pd.DataFrame({"oee": [0.9]}), "test-ml-bucket", "run2")

    # Both dated copies survive independently...
    for run_id, expected in [("run1", 0.1), ("run2", 0.9)]:
        obj = s3.get_object(Bucket="test-ml-bucket", Key=f"training-sets/{run_id}.parquet")
        df = pd.read_parquet(io.BytesIO(obj["Body"].read()))
        assert df["oee"].iloc[0] == expected

    # ...but "latest" always points at the most recent run, not the first.
    obj = s3.get_object(Bucket="test-ml-bucket", Key="training-sets/latest.parquet")
    latest = pd.read_parquet(io.BytesIO(obj["Body"].read()))
    assert latest["oee"].iloc[0] == 0.9


if __name__ == "__main__":
    test_load_training_data_returns_only_feature_columns()
    test_load_training_data_drops_rows_missing_any_feature()
    test_load_training_data_empty_table_returns_empty_frame()
    test_upload_training_set_writes_dated_and_latest_keys()
    test_upload_training_set_latest_overwrites_previous_run()
    print("All tests passed.")
