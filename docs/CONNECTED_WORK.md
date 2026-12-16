# Connected work in SeedReflections

This is the knowledge organization phase requested after thread reconstruction. It addresses parts of Releases 3 and 4 of the build plan. Adapter conformance in Release 2 remains separate.

## Automatic organization after import (Phase 3)

Open **Library > Conversations > Connected work > Browse connections** with all projects selected. **From your imports** shows names found automatically. Select one to open source passages, then filter by source or type of evidence. A particular project has its own narrower catalog. If the name you want is missing, use **Trace topic** with alternate spellings or **Find related ideas** with a description.

The organizer checks committed imports on app startup and every 30 seconds between runs. Upload and sync notifications can wake it sooner. Imports finish independently. While the organizer works, the Library shows its status and an untouched list can refresh automatically. **Check progress** refreshes it on demand. Delayed indexing retries automatically. Full traces remain available.

- The organizer considers up to 12 distinctive names from titles, preferring those shared across apps and then across conversations. It looks for acronyms and names with internal capitals. It can miss lowercase names, other scripts and ideas absent from titles. A title alone does not establish a connection.
- An automatic topic contains literal matches in messages and recovered text, with up to 20,000 distinct matching messages per name. Oversized names are set aside while they remain selected. Try a more specific phrase. File contents outside recovered text still need separate review.
- Topics are shared only within the unrestricted workspace. Personal traces, saved searches, confirmations and exclusions remain scoped to the member and project. A change in the top names can rotate a topic out of this list. Save an important search to keep it accessible. Nothing here renames, merges or moves an original conversation.
- A new name needs a historical pass. Established names update from new or changed conversations based on import IDs and conversation metadata. Changes made outside the import process can require a manual trace. A new import invalidates older preview generations. If another import arrives mid-scan, the worker retains progress under the earlier revision and catches up before serving it. An unchanged workspace requires no message scan.
- The organizer uses the existing topic database and a background thread in the API process. It records a workspace import fingerprint, per-thread metadata fingerprints and passage addresses. No external model, scheduler or new cloud service is required. Leave room for transaction files and backups. If the database reaches its size limit, check available space and server logs before retrying.

## Open indexed topics (Phase 3)

In **Library > Conversations > Connected work**, enter a topic and choose **Open topic**. The first lookup can take time because it traces the original messages. Later visits can open a page of up to 12 passages directly from the catalog. The date above the results shows when the index was built. **Refresh full history** or **Trace topic** includes subsequent imports and edits. Use **Find related ideas** for a new search by meaning.

- Use **Browse connections > Organize recurring topics** to index up to 12 new names from titles that recur across source apps in one pass. Open a name under **Indexed topics** or **Saved topics**. A title alone does not count as a matching passage. A batch skips names that exceed the 20,000 matches per topic or 50,000 total limit. Use a narrower phrase if a name is too broad.
- Choose a source app or explore purpose, changes, decisions, methods, implementation, proposals and questions. A passage can belong to several groups. Wording gives clues and a personal label can override the grouping. The preview makes room for an early dated user statement of purpose, later changes and different apps. It can still miss an important passage. Use the full timeline for chronology.
- Open the original message to check who said it and read the surrounding exchange. A possible correction from the next two turns in the main transcript is shown separately. Recovered alternate turns do not borrow context from that transcript. An app name cannot establish which model wrote a reply. An early mention cannot establish who originated an idea.

The catalog links a topic to passages across conversations. One passage can be reached through multiple topics without moving or merging files or conversations. Connected work uses topics and evidence groups. The automatic list is a starting point. A complete project hierarchy and classification of every message remain outside this feature.

### Retrieval and storage

The workspace assistant can use the same catalog through `correlate_across_threads`. A preview contains bounded excerpts, source IDs, positions, dates, speaker roles, match types and a continuation offset. Only literal matches and personally confirmed connections qualify. A nearby possible correction is marked unconfirmed. For comprehensive or current evidence request `full_history`. Newest-first requests also use the full trace. Attached-only mode disables archive correlation. No model is needed to organize or browse indexed topics.

The app stores topic names, source addresses, labels derived from wording and hashes in `topic-catalog/<database filename>.addresses-v1.sqlite3` beside the unified database. Protect this metadata with the same care as the archive. Each lookup checks the member, workspace, project and allowed conversation set. The app rereads selected passages and verifies source metadata and content hashes before returning them. Counts reflect the indexed snapshot. A missing or stale preview can fall back to the full trace. A successful Library trace can refresh the addresses. Personal marks remain in the main database.

The catalog database has a 128 MiB page limit. Allow extra space for transaction journals and backups. If the catalog cannot be written the full trace remains available. The catalog is separate from the local semantic index below. A quick preview does not accelerate an exhaustive search by meaning.

## Find a subject

In Library → Conversations, expand **Connected work**. Browse names that recur in titles on multiple platforms or files with identical SHA-256 digests in several conversations. Filter these suggestions by name or filename. A file group identifies equal contents even when filenames differ. Different files can share a name.

To follow an idea, enter its name and any alternate spellings separated by a vertical bar. For example, use `Orchid Harbor | Orchid-Harbor | OHX`. The Correlate topic button also opens this view. Suggestions based on titles can produce no message matches when a name appears only in a title.

- **Conversations** shows a representative passage for each thread. Select a platform or speaker to narrow the set.
- **Timeline** shows each matching message in date order across all stored branches. Undated messages appear last. A date is evidence of a recorded message, never proof of first authorship. Times without a zone retain their recorded local value.
- **My labels** shows the passages you marked. Use the passage menu to mark a decision, question, revision, continuation, contradiction, implementation or quotation. The overview links to the earliest dated user match, latest dated match and latest dated labels. A label does not alter a project decision.
- **Keep thread separate** removes a thread from this topic. Open **Kept separate** to restore it. Save a topic to run it again after import. Exclusions and labels belong to the member, workspace, project scope and normalized query. Changing names or their order creates a different query.
- **Open original message** jumps into the source branch. **Return to connected work** returns to the results. File groups open the owning conversation.

## Discover ideas across platforms

Use **Trace topic** for names and identifiers. Use **Find related ideas** for a description such as "recover deleted files". This also scans for the literal words. The **Suggestions** view can find a passage about restoring lost documents from a backup even when the exact phrase is absent. Avoid very short acronyms alone. The bundled encoder is intended for English. It can miss paraphrases, misunderstand negation or rank boilerplate highly.

1. **Browse connections** lets you return to the current scan after leaving the page. The first pass on a large archive can take an hour or more. You can run a literal trace meanwhile. **Stop scan** cancels further work at a checkpoint. The next scan reads the archive again and reuses completed batches of vectors.
2. Inspect **Suggestions** and optionally select **Include weaker suggestions** to trade precision for recall. Each suggestion shows an original passage. Check its surrounding exchange and speaker before deciding. **Confirm connection** adds that passage to this topic for you. **Undo confirmation** reverses it. A confirmed passage is recognized by thread, message ID and excerpt digest on future scans. Revisions can invalidate that match. Use **Keep thread separate** to exclude an unrelated thread from this topic.
3. **Show map** groups the current page by source platform. Select a source to filter. Select a passage to read it and **Explore connections** to see up to six other conversations in this trace. Connections can reflect matching file hashes, repeated excerpts or multiple uncommon words. Repeated text may be a copy. Dashed paths indicate suggestions. Nothing automatically merges or renames threads.
4. **Evidence brief** shows dated excerpts by purpose, decision, method, proposal and other categories. Automatic cues come from wording. Personal labels take priority. The assistant correlation tool receives confirmed connections and literal results with separate match labels. Unconfirmed suggestions stay out of that tool.

## Operating the local index

Rebuild the Docker image to install the encoder. For a source install, install requirements and run `python scia_api/semantic_model.py` under the service account. The installer fetches two pinned public model files and verifies their SHA-256 digests. Set `SEED_SEMANTIC_MODEL_DIR` consistently during install and runtime to override the default cache. See [model notice](SEMANTIC_MODEL_NOTICE.txt). Literal browsing works without the encoder.

Discovery runs on the machine hosting the archive. On hosted accounts that is the server. Discovery sends no text to a model provider. Treat the derived vectors as private data. The semantic-v1 directory beside the application database contains workspace-specific SQLite caches keyed by model revision and message content digest. Cache writes are budgeted at roughly 512 MiB per workspace plus SQLite overhead. Uncached messages are still evaluated. Full workspace scans prune unused vector rows. Project-only scans leave other projects' cache rows alone.

The scanner compares overlapping 600-character windows from user, human, assistant and model messages of at least 12 characters. It keeps the best passage per thread outside the exact results, deduplicates identical snippets and returns up to 100 candidates. Scores are similarities, never probabilities of common origin. The default threshold is 0.46 and the optional lower threshold is 0.30. The cap applies before view filters and exclusions. Check aliases, literal evidence and the source thread if results look incomplete.

## Evidence and limits

The scanner checks literal names at word boundaries, ignoring case. It scans stored messages and recovered supplemental text. Blank file-only turns are outside the text count. A repeat is identical message text after trimming outer whitespace, counted across the full trace before filtering. It does not establish which copy came first. The app label identifies where the message was captured. It does not identify the model.

No model is required for literal browsing. A trace runs on demand in a background worker and expires after 15 minutes of inactivity or a server restart. Refresh a topic after imports or edits. The current queue is process-local and intended for a single application worker. Traces above 20,000 matching messages require a narrower query. Binary attachment contents are outside this text scan. File matching uses recovered bytes.

The workspace assistant's correlation tool can request alternate names, specific roles and platforms, newest first and continuation offsets. It receives excerpts in bounded JSON pages. Personal exclusions apply to the same exact topic and project scope. This is a display preference, not an access control on other searches. Model interpretation still requires verification against the underlying messages.

## Warm the hosted index

After verifying a backup and confirming the deployed image includes the encoder, run the following from the production checkout. Replace WORKSPACE_ID and COUNT with the authorized hosted workspace and its count from tenant_conversations.

```sh
docker compose -f docker-compose.prod.yml exec -T seed-reflections python scripts/index_workspace.py --workspace WORKSPACE_ID --expected COUNT
```

Only omit --workspace on a single populated hosted archive after confirming ownership. The script checks the expected conversation count before work begins. The threads total may include additional unified conversations in that same workspace. Source database connections use SQLite read-only mode. Leave room for the index, database journals, and the next backup including its temporary database copy.

For a separate offline worker, use the deployed image with networking disabled and mount the application data volume read-only at /data. Mount just its semantic-v1 subdirectory writable at /index/semantic-v1 with --cache-root /index. The application user must own the cache directory. On a read-only mount, SQLite in WAL mode may require existing -wal and -shm sidecars. In that case hold normal read-only connections from the application container to both databases during the scan. Never use immutable mode on a live database.

Schedule one indexing job at a time. Progress is reported every 10,000 messages. A failed run can restart with the same command and reuse committed batches. Check the exit code and final JSON report. Run again with --query and a different topic to test reuse across processes. With unchanged eligible content expect zero new encodings. The index accelerates embedding generation. Queries still read source text and score windows. Inspect the actual matched exchanges before treating a suggestion as a connection.

## Reproduce the archive check

Run `python scripts/check_knowledge.py /path/to/archive.db "Orchid Harbor | OHX"` with a subject present in a single populated hosted archive copy. The checker opens the archive read-only and stores test labels in an isolated temporary database. It checks each excerpt against its original message, verifies all assistant page boundaries, exercises exclusion and restoration and checks one shared file group if present. It reports aggregate counts. It never calls an AI provider.

Add `--semantic` to also check suggestion origins and confirmation/undo using a temporary vector cache. A successful source check proves the excerpt exists. Relevance requires separate judgment.

Run `python -m pytest tests/test_auto_topics.py tests/test_topic_catalog.py tests/test_knowledge.py tests/test_knowledge_browser.py tests/test_semantic_discovery.py` for synthetic tests with the encoder installed. The browser test needs Playwright Chromium and the built workspace embed.
