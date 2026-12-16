"""Copy or recover private SeedReflections snapshots with the official cf CLI.

No deletion or public access operations. An independently retained manifest
digest identifies a complete snapshot. Never pipe unverified data into a restore.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time

KINDS = ("archive", "media", "backups")
BLOCK = 32 * 1024 * 1024


def digest(data):
    return hashlib.sha256(data).hexdigest()


def checked(value):
    if not isinstance(value, str) or not re.fullmatch("[0-9a-f]{64}", value):
        raise ValueError("Invalid SHA-256")
    return value


class Bucket:
    def __init__(self, kind):
        if kind not in KINDS:
            raise ValueError("Unknown destination")
        account_file = Path("/opt/sr-r2/account-id")
        self.account = (account_file.read_text().strip() if os.name == "posix" and account_file.is_file()
                        else os.environ.get("CLOUDFLARE_ACCOUNT_ID", ""))
        if not re.fullmatch("[0-9a-f]{32}", self.account):
            raise RuntimeError("An explicit Cloudflare account ID is required")
        self.name = "seedreflections-" + kind
        self.cli = shutil.which("cf.cmd" if os.name == "nt" else "cf")
        if not self.cli:
            raise RuntimeError("Install cf before running")

    def run(self, op, key, *args):
        cmd = [self.cli, "r2", "objects", op, key, "--bucket-name", self.name, *args]
        result = subprocess.run(cmd, capture_output=True, timeout=360,
                                env=dict(os.environ, CLOUDFLARE_ACCOUNT_ID=self.account,
                                         DISABLE_TELEMETRY="1"))
        if result.returncode:
            msg = result.stderr.decode(errors="replace")
            codes = re.findall(r"\b(?:[45]\d\d|1\d{4})\b", msg)
            raise RuntimeError(f"cf {op} failed for {self.name} ({codes[:3]})")
        return result.stdout

    def get(self, prefix, sha):
        data = self.run("get", prefix + checked(sha))
        if digest(data) != sha:
            raise ValueError(f"Bad R2 readback for {prefix}{sha}, got {len(data)} bytes")
        return data

    def put(self, prefix, data):
        sha = digest(data)
        if prefix == "part-v1-":
            # Reuse an existing object only after hashing its actual bytes.
            # A miss still requires successful upload and full readback.
            try:
                self.get(prefix, sha)
                return sha
            except RuntimeError:
                pass
        with tempfile.TemporaryDirectory(prefix="sr-r2-") as scratch:
            part = Path(scratch, "part")
            part.write_bytes(data)
            for attempt in range(3):
                try:
                    self.run("put", prefix + sha, "--file", str(part),
                             "--content-type", "application/octet-stream")
                    self.get(prefix, sha)
                    return sha
                except (RuntimeError, subprocess.TimeoutExpired, ValueError):
                    if attempt == 2:
                        raise
                    time.sleep(3 * (attempt + 1))


def copy(source, bucket, label, expected=None, producer=None):
    if not re.fullmatch(r"[\w.-]{1,128}", label):
        raise ValueError("Invalid snapshot label")
    total, sha, chunks = 0, hashlib.sha256(), []
    while data := source.read(BLOCK):
        chunks.append(bucket.put("part-v1-", data))
        sha.update(data)
        total += len(data)
        print(f"{label}: {total} bytes verified", file=sys.stderr, flush=True)
    if producer is not None and producer.wait() != 0:
        raise RuntimeError("Snapshot producer failed")
    if not total or (expected and sha.hexdigest() != checked(expected)):
        raise ValueError("Empty or changed source, no manifest published")
    manifest = dict(version=1, bucket=bucket.name, label=label, size=total,
                    sha256=sha.hexdigest(), parts=chunks)
    ref = bucket.put("manifest-v1-", json.dumps(manifest, sort_keys=True).encode())
    return dict(label=label, bucket=bucket.name, size=total, sha256=sha.hexdigest(), manifest=ref)


def recover(bucket, ref, target=None):
    manifest = json.loads(bucket.get("manifest-v1-", checked(ref)))
    if manifest["version"] != 1 or manifest["bucket"] != bucket.name:
        raise ValueError("Wrong manifest")
    sha, total = hashlib.sha256(), 0
    for part in manifest["parts"]:
        block = bucket.get("part-v1-", checked(part))
        sha.update(block)
        total += len(block)
        if target is not None:
            target.write(block)
    if not total or total != manifest["size"] or sha.hexdigest() != manifest["sha256"]:
        raise ValueError("Whole snapshot verification failed")
    return dict(label=manifest["label"], verified=total, sha256=sha.hexdigest())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kind", choices=KINDS)
    parser.add_argument("action", choices=["copy", "restore", "verify"])
    parser.add_argument("source")
    parser.add_argument("--sha256")
    parser.add_argument("--out")
    args = parser.parse_args()
    bucket = Bucket(args.kind)
    if args.action == "copy":
        path = Path(args.source)
        with path.open("rb") as source:
            result = copy(source, bucket, path.name, args.sha256)
    elif args.action == "restore":
        if not args.out:
            parser.error("Specify a new --out path")
        dest = Path(args.out)
        partial = dest.with_name(dest.name + ".unverified")
        with partial.open("xb") as stream:
            result = recover(bucket, args.source, stream)
        os.link(partial, dest)
        partial.unlink()
    else:
        result = recover(bucket, args.source)
    print(json.dumps(result), flush=True)


if __name__ == "__main__":
    main()
