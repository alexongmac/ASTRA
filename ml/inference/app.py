"""OEE anomaly-score Inference API.

Loads the latest registered "oee-anomaly-detector" model from MLflow at
startup and serves a single /score endpoint that scores one run's OEE
metrics. The service never touches RDS - it only talks to MLflow (for the
model) and the caller (for the features), matching the diagram's FastAPI
"OEE anomaly score" box.

The expected request fields come from the model's own MLflow signature
(recorded at training time by ml/trainer/train.py), not a hardcoded column
list here - that keeps inference and training from silently drifting apart
if the trainer's feature set ever changes.

Environment:
  MLFLOW_TRACKING_URI    MLflow server, e.g. http://mlflow.mlops.svc:80
  MLFLOW_MODEL_NAME      registered model name (default: oee-anomaly-detector)
  MLFLOW_MODEL_VERSION   specific version/stage to load (default: latest)
"""

import os
from contextlib import asynccontextmanager
from typing import Optional

import mlflow
import mlflow.sklearn
import pandas as pd
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field, create_model

MODEL_NAME = os.environ.get("MLFLOW_MODEL_NAME", "oee-anomaly-detector")
MODEL_VERSION = os.environ.get("MLFLOW_MODEL_VERSION", "latest")

# Populated at startup (load_model) and used by every request afterward.
# A plain module-level dict, not a class, because there's exactly one model
# and one schema for the life of the process - the pod restarts to pick up
# a newly promoted model version rather than hot-swapping it.
state: dict = {"model": None, "feature_columns": None, "RequestModel": None}


def load_model() -> None:
    tracking_uri = os.environ["MLFLOW_TRACKING_URI"]
    mlflow.set_tracking_uri(tracking_uri)

    model_uri = f"models:/{MODEL_NAME}/{MODEL_VERSION}"
    model_info = mlflow.models.get_model_info(model_uri)
    if model_info.signature is None:
        raise RuntimeError(
            f"{model_uri} has no logged signature - ml/trainer/train.py always "
            "logs one via infer_signature, so this model wasn't produced by it."
        )

    feature_columns = [col.name for col in model_info.signature.inputs.inputs]

    # The raw sklearn estimator, not mlflow.pyfunc.load_model: pyfunc's
    # .predict() only returns the -1/1 classification, but /score also
    # reports decision_function's continuous anomaly score. Schema
    # enforcement that pyfunc would have done is instead done by hand below,
    # against this same feature_columns list.
    model = mlflow.sklearn.load_model(model_uri)

    # A dynamic pydantic model so FastAPI's request validation and generated
    # OpenAPI schema match this model's actual feature columns, rather than
    # a hardcoded set that could drift from what was really trained on.
    request_model = create_model(
        "ScoreRequest",
        **{col: (float, Field(..., description=f"OeeSummary.{col}")) for col in feature_columns},
    )

    state["model"] = model
    state["feature_columns"] = feature_columns
    state["RequestModel"] = request_model


@asynccontextmanager
async def lifespan(app: FastAPI):
    load_model()
    yield


app = FastAPI(title="ASTRA OEE Anomaly Inference API", lifespan=lifespan)


class ScoreResponse(BaseModel):
    anomaly_score: float = Field(..., description="decision_function output; lower is more anomalous")
    is_anomaly: bool
    model_name: str
    model_version: Optional[str] = None


@app.get("/health")
def health():
    if state["model"] is None:
        raise HTTPException(status_code=503, detail="Model not loaded")
    return {"status": "ok", "model_name": MODEL_NAME, "feature_columns": state["feature_columns"]}


# A plain dict body (validated against the dynamically built RequestModel
# inside the handler) rather than a fixed pydantic parameter: FastAPI
# resolves parameter types at import time, before load_model() has run, so a
# type built from the model's own signature can't be declared as the route
# signature itself.
@app.post("/score", response_model=ScoreResponse)
def score(payload: dict):
    if state["model"] is None:
        raise HTTPException(status_code=503, detail="Model not loaded")

    try:
        validated = state["RequestModel"](**payload)
    except Exception as e:
        raise HTTPException(status_code=422, detail=str(e)) from e

    row = pd.DataFrame([validated.model_dump()])[state["feature_columns"]]

    anomaly_score = float(state["model"].decision_function(row)[0])
    prediction = int(state["model"].predict(row)[0])

    return ScoreResponse(
        anomaly_score=anomaly_score,
        is_anomaly=prediction == -1,
        model_name=MODEL_NAME,
        model_version=MODEL_VERSION,
    )
