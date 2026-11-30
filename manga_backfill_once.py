"""One-off backlog recovery scoped to 28–30 Nov 2026 (ICT)."""
import argparse
from dataclasses import asdict
from hashlib import sha256
import json
from pathlib import Path
import time
from urllib.parse import urlsplit

import go_manga_monitor as gm
from delivery_ledger import decode

START = "2026-11-28"
END = "2026-11-30"
PAGES = 10


def collect(scraper, state, ledger_doc):
    known = {(entry["url"], entry["chapter"]) for entry in ledger_doc["entries"].values()
             if entry["kind"] == "card" and entry["status"] in ("accepted", "unknown")}
    rows, missing = [], []
    cards = scraper.scrape_list_page(pages=PAGES)
    for info in cards:
        key = info["url"]
        baseline = state.get_last_chapter(key)
        baseline_date = state.get_last_chapter_date(key)
        if baseline_date and baseline_date < START and str(baseline).isdigit() and info["latest_chapter"].isdigit():
            if int(info["latest_chapter"]) <= int(baseline):
                continue
        manga = scraper.scrape_manga_detail(key)
        time.sleep(gm.REQUEST_DELAY)
        if not manga or not manga.chapters:
            missing.append(key)
            continue
        matches = []
        for chapter in manga.chapters:
            if not chapter.number.isdigit() or not START <= chapter.date <= END:
                continue
            if (key, chapter.number) in known:
                continue
            if str(baseline).isdigit() and int(chapter.number) <= int(baseline):
                continue
            if urlsplit(chapter.url).netloc != gm.SOURCE_HOST:
                raise ValueError("unexpected chapter host")
            matches.append(chapter)
        if matches:
            matches.sort(key=lambda c: (c.date, int(c.number)))
            manga.chapters = []
            manga.title = info["title"]
            manga.cover_image = manga.cover_image or info["cover_image"]
            rows.append({"manga": asdict(manga), "new_chapters": [asdict(c) for c in matches]})
    if missing:
        raise RuntimeError(f"Incomplete scan: no chapters for {len(missing)} detail page(s)")
    if not rows:
        raise RuntimeError("No dated undelivered chapters identified")
    print(f"[SCAN] {len(cards)} list entries; {len(rows)} manga; "
          f"{sum(len(row['new_chapters']) for row in rows)} eligible chapters")
    return rows


def send(rows, notifier, bookmarks):
    failures = []
    for row in rows:
        manga = gm.Manga.from_dict(row["manga"])
        if gm.manga_identity_url(manga.url) != manga.url:
            raise ValueError("unexpected manga identity")
        chapters = [gm.Chapter(**c) for c in row["new_chapters"]]
        if not chapters or any(not c.number.isdigit() or not START <= c.date <= END
                               or urlsplit(c.url).netloc != gm.SOURCE_HOST for c in chapters):
            raise ValueError("unexpected backlog chapter")
        update = {"manga": manga, "new_chapters": chapters,
                  "previous_chapter": str(int(chapters[0].number) - 1),
                  "is_bookmarked": bookmarks.is_bookmarked(manga.url)}
        if notifier.send_update(update):
            print(f"[RECEIPTS] {manga.title}: {', '.join(c.number for c in chapters)}")
        else:
            failures.append(manga.title)
            print(f"[NOT CONFIRMED] {manga.title}")
        time.sleep(0.5)
    if not notifier.flush_favorites_summary():
        failures.append("favorites")
    if failures:
        raise RuntimeError(f"{len(failures)} not completely confirmed; inspect delivery ledger before retry")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("mode", choices=("preview", "send"))
    p.add_argument("manifest", type=Path)
    p.add_argument("--expected-sha256")
    args = p.parse_args()
    if args.mode == "preview":
        ledger = decode(gm.DELIVERY_FILE.read_bytes())
        rows = collect(gm.GoMangaScraper(), gm.StateManager(gm.STATE_FILE), ledger)
        raw = json.dumps(rows, ensure_ascii=False, separators=(",", ":")).encode()
        args.manifest.write_bytes(raw)
        print(f"[PREVIEW] SHA-256 {sha256(raw).hexdigest()}; no Telegram calls")
        return
    raw = args.manifest.read_bytes()
    if sha256(raw).hexdigest() != args.expected_sha256:
        raise ValueError("manifest must exactly match the reviewed preview")
    if not gm.TELEGRAM_BOT_TOKEN or not gm.TELEGRAM_CHAT_ID:
        raise RuntimeError("production Telegram configuration unavailable")
    send(json.loads(raw), gm.TelegramNotifier(gm.TELEGRAM_BOT_TOKEN, gm.TELEGRAM_CHAT_ID),
         gm.BookmarkManager(gm.BOOKMARKS_FILE))


if __name__ == "__main__":
    main()
