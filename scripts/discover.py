#!/usr/bin/env python3
"""Discover listings from a Quixel storefront, resuming its last incomplete scan."""
import argparse
import json
from pathlib import Path
import re
from urllib.parse import parse_qs, quote, urlsplit

from catalog_store import DEFAULT, atomic_write, build, merge
from fab_http import FAB, ID, session


def search_url(url, seller):
    parts = urlsplit(url)
    return (parts.scheme == "https" and parts.netloc == "www.fab.com"
            and parts.path == "/i/listings/search"
            and parse_qs(parts.query).get("seller") == [seller])


def page_data(body, first, seller):
    if first:
        match = re.search(r'<script\b[^>]*\bid="js-json-data-prefetched-data"[^>]*>(.*?)</script>', body, re.S)
        if not match:
            raise ValueError("storefront data missing (possible access challenge)")
        pages = [value for key, value in json.loads(match[1]).items()
                 if key.startswith("/i/listings/search?") and search_url(FAB + key, seller)]
        if len(pages) != 1:
            raise ValueError("expected one seller search in storefront")
        data = pages[0]
    else:
        data = json.loads(body)
    if not isinstance(data, dict) or not isinstance(data.get("results"), list) or "next" not in data:
        raise ValueError("incomplete discovery page")
    following = data["next"]
    if following is not None and (not isinstance(following, str) or not search_url(following, seller)
                                  or not parse_qs(urlsplit(following).query).get("cursor")):
        raise ValueError("unexpected continuation URL")
    rows = {}
    for item in data["results"]:
        uid = item["uid"]
        if (not ID.fullmatch(uid) or item["user"]["sellerName"] != seller
                or not isinstance(item["title"], str) or not item["title"].strip()):
            raise ValueError("invalid seller listing")
        images = [image for group in item.get("thumbnails") or [] for image in group["images"]
                  if urlsplit(image["url"]).netloc in {"media.fab.com", "cdn1.epicgames.com"}
                  and image["url"].startswith("https://")]
        image = min(images, key=lambda entry: abs(entry["width"] - 320), default=None)
        rows[uid] = dict(id=uid, title=item["title"], url=f"{FAB}/listings/{uid}",
                         thumbnail=image["url"] if image else "", category="", tags=[])
    return rows, following


def scan(path, seller, pages, request):
    first = f"{FAB}/sellers/{quote(seller)}"
    checkpoint = path.with_suffix("." + seller.split()[-1].lower() + ".scan.json")
    state = json.loads(checkpoint.read_bytes()) if checkpoint.exists() else {}
    url = state.get("next") or first
    seen = set(state.get("seen", [])) if state.get("next") else set()
    restarted = False
    count = 0
    while not pages or count < pages:
        if url != first and not search_url(url, seller):
            raise ValueError("invalid saved cursor URL")
        status, _, body = request(url)
        if url != first and status in {400, 404, 410, 422} and not restarted:
            print("Cursor rejected. Restarting this seller from page one.", flush=True)
            restarted = True
            url = first
            seen.clear()
            continue
        if status != 200:
            raise ValueError(f"discovery paused at HTTP {status}")
        rows, following = page_data(body, url == first, seller)
        if following and (following == url or following in seen):
            raise ValueError("repeated cursor, scan paused")
        def apply(records):
            changed = False
            for uid, row in rows.items():
                if uid not in records:
                    records[uid] = row
                    changed = True
                else:
                    record = records[uid]
                    for key in ("title", "thumbnail"):
                        if row[key] and record.get(key) != row[key]:
                            record[key] = row[key]
                            changed = True
            return changed
        merge(path, apply)
        seen.add(url)
        atomic_write(checkpoint, json.dumps(dict(next=following, seen=sorted(seen) if following else [])))
        count += 1
        print(f"{seller} page {len(seen)}: {len(rows)} listings", flush=True)
        if following is None:
            print("Scan complete.", flush=True)
            return
        url = following
    print("Page limit reached. Cursor saved.", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("seller", choices=["megascans", "megaplants"])
    parser.add_argument("--catalog", type=Path, default=DEFAULT)
    parser.add_argument("--pages", type=int, default=0, help="page budget for this run (0 for all)")
    parser.add_argument("--cookies", type=Path, metavar="FILE")
    parser.add_argument("--interval", type=float, default=5)
    args = parser.parse_args()
    if args.pages < 0 or not 5 <= args.interval < float("inf"):
        parser.error("use a nonnegative page limit and interval >= 5")
    try:
        with session(args.cookies, args.interval) as request:
            try:
                scan(args.catalog.resolve(), "Quixel " + args.seller.capitalize(), args.pages, request)
            finally:
                build(args.catalog.resolve())
    except KeyboardInterrupt:
        parser.exit(130, "Interrupted. Resume with the same command.\n")
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.exit(1, f"{error}\n")
