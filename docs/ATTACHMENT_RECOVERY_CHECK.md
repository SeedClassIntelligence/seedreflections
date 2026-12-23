# Checking missing ChatGPT files

Run the inventory on the server as an authorized operator with a private output directory. Select only the workspace being checked. Keep both the resulting manifest and any prepared bundle out of source control.

```sh
python scripts/plan_asset_recovery.py --inventory /data/archive.db --workspace "$WORKSPACE_ID" > missing.links
```

Copy the manifest privately to the computer holding the original export. Run the following in that checkout.

```sh
python scripts/plan_asset_recovery.py "CHAT GPT.zip" missing.links
```

This reads the original ZIP without reimporting it. Each line in the manifest contains a hash of the provider conversation ID, message ID and file ID, plus the expected byte count when known. Duplicate and ambiguous matches are excluded. The scanner reads selected members through EOF for ZIP integrity. A match establishes a candidate with matching references, not an independent original content hash. Counts cover eligible ChatGPT export references only. Sandbox output URLs, Clipper references and other providers require separate source material.

Only if authorized to prepare a transfer, add `--output NEW_PRIVATE_DIRECTORY`. This creates a new files.zip and links file. The server's existing `scripts/restore_matched_assets.py files.zip links` runs a second verification against the hosted records by default. It currently requires a single populated hosted workspace. Review conflicts, backup verification, storage quota and space before any separately authorized application. Recheck attachment counts, blob digests and index refresh afterward.
