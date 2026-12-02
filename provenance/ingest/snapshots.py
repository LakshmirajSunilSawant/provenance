"""Object storage for source snapshots (PRD stack: "object storage for source snapshots").

Raw source bytes are stored content-addressed (sha256), so every document
version and every decision can be traced back to the exact bytes that were
ingested. Two backends:

  * a local directory (default: data/snapshots), and
  * S3 or any S3-compatible store (MinIO, GCS interoperability) when
    PROVENANCE_SNAPSHOTS=s3://bucket/prefix, through boto3.

Writes are idempotent: the same bytes always map to the same address.
"""
from __future__ import annotations

import hashlib
import io
import os
import tarfile
from pathlib import Path


class SnapshotStore:
    def __init__(self, url: str | None = None):
        url = url or os.environ.get("PROVENANCE_SNAPSHOTS", "data/snapshots")
        self.url = url
        if url.startswith("s3://"):
            import boto3
            bucket, _, prefix = url[5:].partition("/")
            self.bucket, self.prefix = bucket, prefix.strip("/")
            self.s3 = boto3.client("s3", endpoint_url=os.environ.get("PROVENANCE_S3_ENDPOINT") or None)
            self.root = None
        else:
            self.root = Path(url)
            self.root.mkdir(parents=True, exist_ok=True)
            self.s3 = None

    def put(self, data: bytes, suffix: str = "") -> str:
        digest = hashlib.sha256(data).hexdigest()
        key = f"{digest[:2]}/{digest}{suffix}"
        if self.s3 is not None:
            full = f"{self.prefix}/{key}" if self.prefix else key
            self.s3.put_object(Bucket=self.bucket, Key=full, Body=data)
        else:
            p = self.root / key
            if not p.exists():
                p.parent.mkdir(parents=True, exist_ok=True)
                tmp = p.with_suffix(p.suffix + ".tmp")
                tmp.write_bytes(data)
                tmp.replace(p)
        return f"sha256:{digest}{suffix}"

    def get(self, ref: str) -> bytes:
        digest_suffix = ref.split(":", 1)[1]
        key = f"{digest_suffix[:2]}/{digest_suffix}"
        if self.s3 is not None:
            full = f"{self.prefix}/{key}" if self.prefix else key
            return self.s3.get_object(Bucket=self.bucket, Key=full)["Body"].read()
        return (self.root / key).read_bytes()

    def put_tree(self, root: str | Path) -> str:
        """Snapshot a directory (e.g. a repository) as a deterministic tar archive."""
        root = Path(root)
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w") as tar:
            for p in sorted(root.rglob("*")):
                if p.is_file() and ".git" not in p.parts:
                    info = tarfile.TarInfo(p.relative_to(root).as_posix())
                    data = p.read_bytes()
                    info.size, info.mtime, info.mode = len(data), 0, 0o644
                    tar.addfile(info, io.BytesIO(data))
        return self.put(buf.getvalue(), ".tar")
