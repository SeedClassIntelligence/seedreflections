# Connected work in SeedReflections

This is the knowledge organization phase requested after thread reconstruction. It addresses parts of Releases 3 and 4 of the build plan. Adapter conformance in Release 2 remains separate.

## Find a subject

In Library → Conversations, expand **Connected work**. Browse names that recur in titles on multiple platforms or files with identical SHA-256 digests in several conversations. Filter these suggestions by name or filename. A file group identifies equal contents even when filenames differ. Different files can share a name.

To follow an idea, enter its name and any alternate spellings separated by a vertical bar. For example, use `Orchid Harbor | Orchid-Harbor | OHX`. The Correlate topic button also opens this view. Suggestions based on titles can produce no message matches when a name appears only in a title.

- **Conversations** shows a representative passage for each thread. Select a platform or speaker to narrow the set.
- **Timeline** shows each matching message in date order across all stored branches. Undated messages appear last. A date is evidence of a recorded message, never proof of first authorship. Times without a zone retain their recorded local value.
- **My labels** shows the passages you marked. Use the passage menu to mark a decision, question, revision, continuation, contradiction, implementation or quotation. The overview links to the earliest dated user match, latest dated match and latest dated labels. A label does not alter a project decision.
- **Keep thread separate** removes a thread from this topic. Open **Kept separate** to restore it. Save a topic to run it again after import. Exclusions and labels belong to the member, workspace, project scope and normalized query. Changing names or their order creates a different query.
- **Open original message** jumps into the source branch. **Return to connected work** returns to the results. File groups open the owning conversation.

## Evidence and limits

The scanner checks literal names at word boundaries, ignoring case. It scans stored messages and recovered supplemental text. Blank file-only turns are outside the text count. A repeat is identical message text after trimming outer whitespace, counted across the full trace before filtering. It does not establish which copy came first. The app label identifies where the message was captured. It does not identify the model.

No model is required to browse. A trace runs on demand in a background worker and expires after 15 minutes of inactivity or a server restart. Refresh a topic after imports or edits. The current queue is process-local and intended for a single application worker. Traces above 20,000 matching messages require a narrower query. The results do not include semantic paraphrase search or full-text search of binary attachments.

The workspace assistant's correlation tool can request alternate names, specific roles and platforms, newest first and continuation offsets. It receives excerpts in bounded JSON pages. Personal exclusions apply to the same exact topic and project scope. This is a display preference, not an access control on other searches. Model interpretation still requires verification against the underlying messages.

## Reproduce the archive check

Run `python scripts/check_knowledge.py /path/to/archive.db "Orchid Harbor | OHX"` with a subject present in a single populated hosted archive copy. The checker opens the archive read-only and stores test labels in an isolated temporary database. It checks each excerpt against its original message, verifies all assistant page boundaries, exercises exclusion and restoration and checks one shared file group if present. It reports aggregate counts. It never calls an AI provider.

Run `python -m pytest tests/test_knowledge.py tests/test_knowledge_browser.py` for synthetic tests. The browser test needs Playwright Chromium and the built workspace embed.
