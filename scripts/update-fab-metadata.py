#!/usr/bin/env python3
"""Refresh listing metadata directly in the local Fab catalog."""
import argparse
from contextlib import closing
from datetime import date, datetime, time, timezone
from html.parser import HTMLParser
import json
import logging
from pathlib import Path
import re
import sqlite3
from time import gmtime, time as clock
from urllib.parse import urljoin, urlsplit

from catalog_store import DEFAULT, build, merge, read
from fab_http import FAB, ID, TIMESTAMP, session


class ListingHTML(HTMLParser):
    def __init__(self):
        super().__init__()
        self.canonical = None
        self.heading = False
        self.challenge = False
        self.in_title = False
        self.title = []
        self.in_breadcrumb = False
        self.anchor_type = None
        self.anchor_text = []
        self.categories = []
        self.tags = []

    def handle_starttag(self, tag, attributes):
        attrs = {key: value or "" for key, value in attributes}
        if tag == "link" and attrs.get("rel", "").lower() == "canonical":
            self.canonical = attrs.get("href")
        if tag == "h1":
            self.heading = True
        if tag == "title":
            self.in_title = True
        if attrs.get("id") in {"challenge-form", "cf-challenge-running", "cf-chl-widget-container"}:
            self.challenge = True
        if tag == "nav":
            self.in_breadcrumb = attrs.get("aria-label", "").lower() == "breadcrumb"
        if tag != "a":
            return
        href = attrs.get("href", "")
        if self.in_breadcrumb and "/category/" in href:
            self.anchor_type = "category"
        elif "fabkit-Tag-root" in attrs.get("class", "").split() and "tags=" in href:
            self.anchor_type = "tag"
        else:
            self.anchor_type = None
        self.anchor_text = []

    def handle_data(self, data):
        if self.in_title:
            self.title.append(data)
        if self.anchor_type:
            self.anchor_text.append(data)

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False
        if tag == "nav":
            self.in_breadcrumb = False
        if tag == "a" and self.anchor_type:
            label = " ".join("".join(self.anchor_text).split())
            if label:
                labels = self.categories if self.anchor_type == "category" else self.tags
                labels.append(label)
            self.anchor_type = None

    def is_challenge(self):
        title = "".join(self.title).strip().casefold()
        return self.challenge or title.startswith(("just a moment", "attention required", "access denied"))

    def metadata(self, url):
        if not self.heading or not self.categories:
            raise ValueError("listing heading or category breadcrumb missing")
        if self.canonical:
            canonical = urlsplit(urljoin(url, self.canonical))
            if (canonical.scheme != "https" or canonical.netloc not in {"www.fab.com", "fab.com"}
                    or canonical.path.rstrip("/") != urlsplit(url).path):
                raise ValueError("canonical URL points to a different page")
        return " / ".join(self.categories), list(dict.fromkeys(self.tags))


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def cutoff_date(value):
    try:
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
            raise ValueError
        return datetime.combine(date.fromisoformat(value), time(), timezone.utc)
    except ValueError as error:
        raise argparse.ArgumentTypeError("use YYYY-MM-DD (midnight UTC)") from error


def flush(db, path):
    results = list(db.execute("SELECT id, previous, payload FROM pending"))
    if not results:
        return
    def apply(records):
        changed = False
        for uid, previous, payload in results:
            record = records.get(uid)
            if record is None or record.get("metadataFetchedAt") != previous:
                continue
            if payload is None:
                del records[uid]
            else:
                record.update(json.loads(payload))
            changed = True
        return changed
    merge(path, apply)
    with db:
        db.execute("DELETE FROM pending")


def run(args):
    path = args.catalog.resolve()
    formatter = logging.Formatter("%(asctime)sZ %(message)s")
    formatter.converter = gmtime
    log_file = logging.FileHandler(path.with_suffix(".metadata.log"))
    log_file.setFormatter(formatter)
    logging.basicConfig(level=logging.INFO, handlers=[log_file, logging.StreamHandler()], format="%(message)s")
    with session(args.cookies, args.interval) as request, closing(sqlite3.connect(path.with_suffix(".metadata.sqlite3"))) as db:
        db.execute("CREATE TABLE IF NOT EXISTS pending (id TEXT PRIMARY KEY, previous TEXT, payload TEXT)")
        db.execute("CREATE TABLE IF NOT EXISTS deferred (id TEXT PRIMARY KEY, attempted REAL)")
        flush(db, path)
        failures = dict(db.execute("SELECT id, attempted FROM deferred"))
        pending = []
        for uid, row in read(path)["listings"].items():
            previous = row.get("metadataFetchedAt")
            if not ID.fullmatch(uid) or (previous is not None and not TIMESTAMP.fullmatch(previous)):
                raise ValueError(f"invalid catalog record {uid}")
            if not previous or datetime.fromisoformat(previous.replace("Z", "+00:00")) < args.before:
                pending.append((uid, previous))
        pending.sort(key=lambda item: failures.get(item[0], 0))
        batch = pending[:args.limit or None]
        logging.info("%d eligible, processing %d", len(pending), len(batch))
        deferred = 0
        try:
            for index, (uid, previous) in enumerate(batch, 1):
                url = f"{FAB}/listings/{uid}"
                logging.info("%d/%d %s", index, len(batch), uid)
                try:
                    status, headers, body = request(url)
                    page = ListingHTML()
                    page.feed(body)
                    page.close()
                    if page.is_challenge():
                        raise PermissionError("Fab returned a challenge")
                    payload = None
                    if status == 200:
                        if "html" not in headers.get("content-type", ""):
                            raise ValueError("expected HTML")
                        category, tags = page.metadata(url)
                        fetched = timestamp()
                        if previous and fetched <= previous:
                            raise ValueError("clock precedes last update")
                        payload = json.dumps(dict(metadataFetchedAt=fetched, metadataSource="curl",
                                                  category=category, tags=tags))
                    elif status != 404:
                        raise ValueError(f"HTTP {status}")
                except PermissionError:
                    raise
                except (ValueError, OSError) as error:
                    logging.warning("Deferred %s: %s", uid, error)
                    with db:
                        db.execute("INSERT OR REPLACE INTO deferred VALUES (?, ?)", (uid, clock()))
                    deferred += 1
                    continue
                with db:
                    db.execute("INSERT INTO pending VALUES (?, ?, ?)", (uid, previous, payload))
                    db.execute("DELETE FROM deferred WHERE id=?", (uid,))
                logging.info("%s HTTP %d saved", uid, status)
                if index % 20 == 0:
                    flush(db, path)
        finally:
            flush(db, path)
            build(path)
        return int(bool(deferred))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("catalog", type=Path, nargs="?", default=DEFAULT)
    parser.add_argument("--before", required=True, type=cutoff_date)
    parser.add_argument("--limit", type=int, default=100, help="maximum listings (0 for all)")
    parser.add_argument("--interval", type=float, default=5)
    parser.add_argument("--cookies", type=Path, metavar="FILE")
    args = parser.parse_args()
    if args.limit < 0 or not 5 <= args.interval < float("inf") or args.before > datetime.now(timezone.utc):
        parser.error("use a nonnegative limit, interval >= 5 and a cutoff through today (UTC)")
    try:
        raise SystemExit(run(args))
    except KeyboardInterrupt:
        parser.exit(130, "Interrupted. Resume with the same command.\n")
    except (OSError, ValueError, sqlite3.Error) as error:
        parser.exit(1, f"{error}\n")
