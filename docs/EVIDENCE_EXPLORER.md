# Archive organization and retrieval

Open **Library → Module Sets → Explore connections**. Search a phrase without quotes. Hyphens and spaces separate tokens. Pick a speaker or source to narrow the result. Open the title to read the evidence and switch between branches. An attachment opens its owning conversation. The excerpt is drawn from available extracted text. A missing reference alone cannot supply a quotation.

## Reading the display

* Local tags are suggestions from the full-text phrase rules in `scia_api/evidence.py`. A thread may have several or none. A name repeated in boilerplate can trigger a tag. Shared topics and platforms show co-occurrence within the filtered set. Neither is proof of origin, ownership or continuation.
* The graph connects the filtered set to its six largest sources and module groups. The adjacent filters include the other groups. Recurring subjects come from the existing subject catalog. The counts describe conversations, not independent corroboration.
* Local semantic suggestions use the pinned encoder on overlapping 2,048-character windows. The returned snippet previews the window. A similarity score is neither a probability nor a verified citation.
* The paid card classifier and the local map have separate counts. Manual and provider assignments remain in the Module System store. Users can browse without clicking Sync or Classify. The legacy classifier still uses compact cards and an explicit provider action.
* In assistant search, use short unquoted phrases and request human-only, earliest results for origin questions. Inspect the actual messages including dates and branch labels. Unquoted searches can fall back to the existing broad search. Quoted literal searches retain the old strict behavior. A provider app label alone does not identify the author or model.

## Operation

The background import organizer reconciles committed import IDs and version changes for recovered files and branch repairs. The worker processes existing workspaces on startup. A per-workspace SQLite sidecar under `evidence-v1` stores searchable token postings, source pointers, digests, module associations and local embeddings. Treat this as private derived data. Contentless search does not make the index anonymous. Retain the source files, archive databases and metadata in the backup policy.

Use SQLite 3.43+ with FTS5 contentless-delete support. The target VM has 3.46.1. Install the repository's pinned local encoder for meaning-based discovery. The application does not fetch models in response to searches. With no model installed, text lookup and the module map work independently.

Each thread is checkpointed. Readers require a published current revision. The worker publishes lexical results before the vector pass, checks for interruptions and resumes missing vectors. Allow more than the 1 GiB free-space guard for index growth, WAL, temporary files and normal backups. That guard is not a storage quota. An interrupted worker can be restarted. Check server logs for retry causes. Do not reset the archive to correct an indexing error.

## Reproduce the checks

Run the following with the project's Python dependencies and Playwright Chromium installed. Install the checksum-pinned model beforehand for local semantic tests.

```sh
python -m pytest -q tests/test_evidence_index.py tests/test_evidence_flow.py tests/test_evidence_browser.py tests/test_auto_topics.py tests/test_archive_rebuild.py tests/test_thread_paths.py tests/test_work_package_reconstruction.py tests/test_semantic_discovery.py
```

For a production rollout, verify a backup and disk headroom first. Record baseline counts per workspace, watch worker progress, compare receipt totals to the originals and verify the next pass skips unchanged records. Confirm project isolation, exact branch navigation, late attachment recovery and cold and warm latency. Roll back the application image if needed and preserve the original archive and sidecars. The old application does not use the evidence sidecar. Check the role labels and relevance on known questions before using suggestions for decisions.
