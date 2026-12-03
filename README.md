# Megascans Catalog

This is a vibe-coded project built with AI assistance.

Open **index.html** directly in your browser. Search by title, category, tags, or ID. Use `tag:wood` or `tag:"fallen leaves"` for an exact tag. The gallery supports category filters, sorting, pagination, and display settings. Browser storage remembers your preferences and position when available. Online thumbnails load as you browse and can be turned off under **Display**.

**catalog.json** holds the authoritative records. Back it up by copying the file. The HTML is a standalone snapshot you can copy to another device. Reopen or reload it after an update. To rebuild it manually after editing the JSON, run:

```sh
python3 scripts/catalog_store.py
```

## Discover listings

Use macOS or Linux with Python 3.10+ and curl. Run from the project folder.

```sh
python3 scripts/discover.py megaplants
python3 scripts/discover.py megascans --pages 2
```

Each seller has its own checkpoint beside the catalog. Repeat a bounded command to continue, or omit `--pages` to finish the seller. After a complete scan, the next run starts a fresh scan. A failed page stays pending. If Fab rejects a cursor, discovery restarts that seller and merges by listing ID. Each accepted page updates titles and available thumbnail URLs, preserves detailed metadata, and leaves listings absent from the scan in place.

## Refresh metadata

Continue the migrated December 1 batch with its original cutoff:

```sh
python3 scripts/update-fab-metadata.py --before 2026-12-01
```

The 8,203 migrated results already meet that cutoff. Each run selects up to 100 older or unstamped records. Repeat the command to continue, use `--limit 0` for all, or change the UTC cutoff to begin a later refresh. A successful response updates category, tags, and fetch time. A listing HTTP 404 removes its record. Both operations require the catalog timestamp to match the value observed before fetching. Deferred requests remain eligible.

Successful requests are journaled to a catalog-specific SQLite file before the next request. Results merge into JSON every 20 listings and on exit. After a hard stop the next metadata run replays the journal. Keep the checkpoint files with their catalog while a run is incomplete. The adjacent metadata log records progress. Both commands regenerate the gallery when they exit.

## Requests

Both commands default to cookie-free access. To use an existing Netscape-format cookie file, add `--cookies /path/to/cookies.txt`. One request runs at a time, with at least five seconds between starts. Use `--interval 10` to slow either command. Both jobs share the request lock and cooldown. Transient failures retry twice. HTTP 429 honors Retry-After (15 minutes by default), and a repeated 429 pauses the job. An access block or challenge also pauses the job. Resume with the same command.
