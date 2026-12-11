"""Checks that the trainer's feature columns still match the oee_summaries
model in the Prisma schema - the "validate data/schema" step of the ML
pipeline.

This is the actual drift this project can introduce: a migration renames or
removes an OeeSummary column (app/prisma/schema.prisma) without updating
FEATURE_COLUMNS here, and the trainer starts failing at the RDS query with no
earlier warning. CI has no database to query directly, so this compares
against the schema file instead, which is the source of truth the real
migration would have changed.
"""

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from train import FEATURE_COLUMNS  # noqa: E402

# app/prisma/schema.prisma lives two directories above ml/trainer/tests/.
SCHEMA_PATH = Path(__file__).parent.parent.parent.parent / "app" / "prisma" / "schema.prisma"

# Maps a Prisma field name to its actual MySQL column name via @map("..."),
# the same mapping Prisma itself applies. A field with no @map uses its own
# name as the column name (e.g. "oee", "availability").
MAP_PATTERN = re.compile(r'^\s*(\w+)\s+\S+.*@map\("(\w+)"\)', re.MULTILINE)
FIELD_PATTERN = re.compile(r"^\s*(\w+)\s+(Float|Int|BigInt|String|DateTime)\??", re.MULTILINE)


def _oee_summary_columns() -> set[str]:
    schema = SCHEMA_PATH.read_text()
    model_match = re.search(r"model OeeSummary \{(.*?)\n\}", schema, re.DOTALL)
    assert model_match, "OeeSummary model not found in schema.prisma - has it been renamed?"
    body = model_match.group(1)

    mapped = dict(MAP_PATTERN.findall(body))
    fields = [name for name, _ in FIELD_PATTERN.findall(body)]
    return {mapped.get(field, field) for field in fields}


def test_feature_columns_exist_in_oee_summary_schema():
    schema_columns = _oee_summary_columns()
    missing = set(FEATURE_COLUMNS) - schema_columns
    assert not missing, (
        f"train.FEATURE_COLUMNS references columns not found in OeeSummary "
        f"(app/prisma/schema.prisma): {sorted(missing)}. Either the schema "
        f"changed and FEATURE_COLUMNS needs updating, or a column was "
        f"renamed and the trainer's SQL query would fail against the real "
        f"database."
    )


if __name__ == "__main__":
    test_feature_columns_exist_in_oee_summary_schema()
    print("Schema check passed.")
