"""Schema-aware Parquet writer with atomic upload-to-tmp + copy-and-delete."""
from __future__ import annotations

import io
import pyarrow as pa
import pyarrow.parquet as pq


def write_parquet(s3, bucket: str, key: str, rows: list[dict], schema: pa.Schema) -> int:
    """Write rows to s3://bucket/key as Parquet. Returns row count.

    Atomic: writes to {key}.tmp, then copies to {key} and deletes tmp. A reader
    that polls {key} will only ever see the final, complete file.
    """
    valid_cols = set(schema.names)
    for row in rows:
        extra = set(row) - valid_cols
        if extra:
            raise ValueError(f"unknown columns for {key}: {sorted(extra)}")

    columns = {name: [row.get(name) for row in rows] for name in schema.names}
    table = pa.table(columns, schema=schema)

    buf = io.BytesIO()
    pq.write_table(table, buf, compression="snappy")

    tmp_key = f"{key}.tmp"
    s3.put_object(Bucket=bucket, Key=tmp_key, Body=buf.getvalue())
    try:
        s3.copy_object(Bucket=bucket, Key=key, CopySource={"Bucket": bucket, "Key": tmp_key})
    finally:
        # Always clean up tmp — even if copy_object failed, so a nightly job
        # that errors mid-write doesn't leak orphaned .tmp objects forever.
        s3.delete_object(Bucket=bucket, Key=tmp_key)
    return table.num_rows
