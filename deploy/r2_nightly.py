"""Create or verify a complete, recoverable three-bucket SeedReflections set.

Run as root from the private, root-owned /opt/sr-r2 installation. Only the
snapshot producer can read the volume. cf runs as the unprivileged sr-r2 user.
"""
import argparse
import datetime
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile

if __package__:
    from .r2_copy import Bucket, KINDS, copy, recover
else:
    from r2_copy import Bucket, KINDS, copy, recover

BASE = Path("/opt/sr-r2")
VOLUME = Path("/var/lib/docker/volumes/seedreflections_seed-reflections-data/_data")
STATE = Path("/var/lib/sr-r2")


def run_as_service():
    import pwd
    user = pwd.getpwnam("sr-r2")
    os.umask(0o077)
    os.chdir(BASE)
    os.environ.clear()
    os.environ.update(HOME=str(STATE), PATH=str(BASE / "bin") + ":/usr/bin:/bin",
                      LANG="C.UTF-8", USER=user.pw_name, LOGNAME=user.pw_name,
                      TMPDIR="/dev/shm")
    if os.getuid() == 0:
        os.setgroups([])
        os.setgid(user.pw_gid)
        os.setuid(user.pw_uid)
    if os.getuid() != user.pw_uid:
        raise PermissionError("Wrong backup account")


def publish(receipts, stamp):
    if [r["bucket"] for r in receipts] != ["seedreflections-" + k for k in KINDS]:
        raise ValueError("Incomplete set")
    payload = json.dumps(dict(version=1, utc=stamp, snapshots=receipts), sort_keys=True).encode()
    key = Bucket("backups").put("set-v1-", payload)
    return dict(set_sha256=key, utc=stamp, snapshots=receipts)


def read_set(key):
    data = json.loads(Bucket("backups").get("set-v1-", key))
    if data["version"] != 1 or [r["bucket"] for r in data["snapshots"]] != [
            "seedreflections-" + k for k in KINDS]:
        raise ValueError("Invalid backup set")
    return data["snapshots"]


def check_receipt(bucket, receipt, stream=None):
    got = recover(bucket, receipt["manifest"], stream)
    if (receipt["bucket"] != bucket.name or got["sha256"] != receipt["sha256"]
            or got["verified"] != receipt["size"]):
        raise ValueError("Snapshot differs from receipt")


def combine(out):
    """Rebuild the input to deploy/restore_snapshot.py without extracting paths."""
    pending = out / "full.partial"
    seen = set()
    with tarfile.open(pending, "x:gz", compresslevel=1) as bundle:
        for kind in KINDS:
            with tarfile.open(out / (kind + ".tar.gz"), "r:gz") as part:
                for entry in part:
                    name = entry.name
                    if (not entry.isfile() or not name or name.startswith("/") or "\\" in name
                            or ":" in name or any(x in ("", ".", "..") for x in name.split("/"))
                            or name in seen):
                        raise ValueError("Unsafe or duplicate backup member")
                    seen.add(name)
                    with part.extractfile(entry) as src:
                        bundle.addfile(entry, src)
    if "archive.db" not in seen:
        raise ValueError("Missing archive.db")
    pending.rename(out / "full.tar.gz")


def upload(kind, stamp):
    # The parent drops privileges permanently after opening the pipe.
    producer = subprocess.Popen([sys.executable, "-B", str(BASE / "r2_snapshot.py"),
                                 str(VOLUME), kind], stdout=subprocess.PIPE)
    with producer:
        run_as_service()
        return copy(producer.stdout, Bucket(kind), f"{stamp}-{kind}.tar.gz", producer=producer)


def nightly():
    import fcntl
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    with open("/run/seedreflections-r2.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        receipts = []
        for kind in KINDS:
            raw = subprocess.check_output([sys.executable, "-B", str(BASE / "r2_nightly.py"),
                                           "upload", kind, stamp])
            receipts.append(json.loads(raw))
        run_as_service()
        return publish(receipts, stamp)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("mode", choices=("nightly", "upload", "verify", "restore"))
    p.add_argument("ref", nargs="?")
    p.add_argument("arg", nargs="?")
    args = p.parse_args()
    if args.mode == "nightly":
        result = nightly()
    elif args.mode == "upload":
        if args.ref not in KINDS:
            p.error("Invalid bucket")
        result = upload(args.ref, args.arg)
    else:
        os.umask(0o077)
        receipts = read_set(args.ref)
        out = None
        if args.mode == "restore":
            if not args.arg:
                p.error("Choose a new staging directory")
            out = Path(args.arg)
            out.mkdir(mode=0o700)
        for kind, receipt in zip(KINDS, receipts):
            if out:
                pending = out / (kind + ".partial")
                with pending.open("xb") as stream:
                    check_receipt(Bucket(kind), receipt, stream)
                pending.rename(out / (kind + ".tar.gz"))
            else:
                check_receipt(Bucket(kind), receipt)
        if out:
            combine(out)
        result = dict(verified=args.ref)
    print(json.dumps(result), flush=True)


if __name__ == "__main__":
    main()
