# Recovering SeedReflections from private R2 storage

SQLite and the original files on the VM remain the working copy. R2 holds
recoverable snapshots. The website does not need a Cloudflare credential.
This process never prunes a backup or removes a live file.

| Private bucket | Contents of a nightly set |
| --- | --- |
| seedreflections-archive | Imported source files under tenant_sources and sources |
| seedreflections-media | Work package attachments and other blobs |
| seedreflections-backups | Databases, indexes, other application data and the set receipt |

Conversation records live in archive.db inside the backups part. Always recover
all three parts from the same set. Whole, pre-existing tar.gz backups have
their own manifests. Server configuration and encryption keys need separate
protection. The application snapshot deliberately excludes replaceable device
and MCP grants just like the original backup tool.

## Production job

The existing root cron invokes deploy/backup.sh. Only hosts with
/opt/sr-r2/enabled use this integration. The VM installation uses
/opt/sr-r2/{r2_nightly,r2_snapshot,r2_copy,backup_snapshot}.py owned by root,
the official cf executable under /opt/sr-r2/bin, a root-owned account-id
file containing the intended account identifier, and a non-login sr-r2
user with a private home at /var/lib/sr-r2. The volume path is specific to
the production Compose project. Verify it before enabling on another host.
Keep the installed scripts synchronized with the reviewed release.

The root producer streams the volume to an uploader running as sr-r2.
Each 32 MiB piece is named by SHA-256 and read back in full. Existing
identical pieces are checked before reuse. A set receipt appears only after
all three manifests pass. The parts are captured sequentially. This is not
an atomic transaction across all source folders. Use a quiet maintenance
window for a coordinated cutover. Small SQLite files use online backup.
Large ones require stable, checkpointed files and a successful quick_check.
Changes while capturing a part abort publication. Check the log for failed
attempts and retry when quiet. Unreferenced pieces can remain after failure.

On this host both pre-deploy and nightly invocations take a full remote set.
Check /var/log/seedreflections-backup.log and the last successful entry in
/var/backups/seedreflections/r2-receipts.jsonl. Keep a copy of the receipt
off the server. Each set is also stored as set-v1-<digest> in the backups
bucket. Confirm the completion timestamp advances daily. If access expires,
renew cf for sr-r2 with the same account and R2 scopes. Check disk capacity
before reverting to local backups. The previous local job writes a full
tarball and prunes old backups. Never enable both schedules.

## Verify and recover

On a trusted recovery machine, install cf, authorize the intended Cloudflare
account for R2 reads and set CLOUDFLARE_ACCOUNT_ID to its exact ID. Make sure
the buckets have no public endpoint. Use an empty staging area with room
for two compressed copies plus the unpacked data. The following commands
take SHA-256 values from the saved receipts, without the object prefixes.

```sh
python deploy/r2_nightly.py verify SET_SHA256
python deploy/r2_nightly.py restore SET_SHA256 new-staging-directory
python deploy/restore_snapshot.py new-staging-directory/full.tar.gz new-isolated-data-directory
```

This drill must use a **new, isolated data directory**. The normal restore
script checks databases and invalidates credentials in the resulting copy.
Inspect it before considering any switch to live use. Never restore directly
over a running application. For a single earlier full tarball or encrypted
settings file, use its own manifest and a new output filename.

```sh
python deploy/r2_copy.py backups restore MANIFEST_SHA256 --out new-full.tar.gz
python deploy/r2_drill.py backups MANIFEST_SHA256
```

The drill command is for tar.gz content only. It stages a temporary compressed
copy and checks individual nonempty databases with SQLite integrity_check.
Encrypted settings require the separately secured recovery key. Verify their
original checksum before decrypting.

R2 storage and Google outbound data transfer can be billable. Check usage
and agree on retention before any cleanup. Deleting shared pieces or applying
an object-expiration rule can break multiple sets.
