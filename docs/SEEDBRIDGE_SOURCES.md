# SeedBridge local source formats

SeedBridge reads only a folder the person explicitly previews and authorizes. It never signs into another AI account, reads browser cookies, or treats a model API key as permission to fetch account history. A hosted SeedReflections server needs the local SeedBridge companion for files on a person's computer. Imported conversations retain source platform, source path, message IDs where available, and the original text in the archive.

## Current intake

| Source | How to supply it | Current parser |
| --- | --- | --- |
| Codex | Local `sessions` folder | JSONL session messages |
| Claude Code | Local `projects` folder | JSONL session messages |
| Gemini CLI | Local `.gemini/tmp` folder | JSON and JSONL sessions, including message patches, checkpoints, and rewinds |
| Jan | Local `threads` folder | JSON and JSONL text messages |
| Aider | Choose a project folder | `.aider.chat.history.md` sessions |
| Open WebUI | Choose a folder containing a user export | JSON chat history and message tree |
| Other AI or work folder | Choose a specific folder | Recognized JSON/JSONL conversations; the local in-app connector also accepts supported documents |

Claude Cowork and Cursor are discovery candidates, but their private desktop data layouts are not validated as conversation sources. LibreChat and AnythingLLM are listed as future export targets, not as working adapters. A detected folder is never evidence that SeedBridge can read its content. Preview reports unsupported, malformed, or changing files before authorization. A source can be disconnected without deleting previously imported evidence.

The current parsers retain text and structural identifiers. They do not import embedded binary attachments from another app's local store. Exports and private app formats can change; a successful synthetic fixture is not a real provider sample. Validate each target with a user-authorized representative export before claiming broad compatibility.

## Companion flow

1. Create a scoped connection token in SeedReflections and pair the companion with the SeedReflections server.
2. Run `seedreflections seedbridge discover` to see known local folders, or select a specific folder yourself.
3. Run `seedreflections seedbridge preview <provider> <folder>` and inspect counts and unreadable files.
4. Run `seedreflections seedbridge connect <provider> <folder> --authorize` to grant read-only access.
5. Run `seedreflections seedbridge push --dry-run`, then `seedreflections seedbridge push`. `watch` repeats the sync for changed files.

Large JSON arrays are read incrementally and sent in bounded batches. A failed batch leaves the source file unmarked, so the next run retries it; the archive reconciles repeated conversation IDs. If a source changes during sync, SeedBridge leaves it unmarked and asks for a retry. A 2 GiB limit applies to JSON export files; local session files have a 250 MiB limit. A folder with more than 10,000 candidate files needs a narrower selection.

## Source boundaries

This is a local-file and export path, not a universal direct cloud-history connector. Cloud history requires a provider-published authorization and resource API. The app's model API keys are for inference and do not grant access to a consumer's prior conversations. The `CONNECTOR_ARCHITECTURE.md` contract governs any future OAuth or MCP source adapters.
