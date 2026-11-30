"""One-time reconciled retry for the two chapters the recipient did not see."""
from time import sleep

import go_manga_monitor as gm
from delivery_ledger import event_key

URL = "https://www.go-manga.com/goddess-abundance-genius/"
NUMBERS = ("59", "60")
EXPECTED_CLAIM = "31702d8defd049b8afc7adbc0b64dd47"


def main():
    scraper = gm.GoMangaScraper()
    manga = scraper.scrape_manga_detail(URL)
    if not manga:
        raise SystemExit("Could not read the current manga page")
    by_number = {c.number: c for c in manga.chapters}
    chapters = [by_number[n] for n in NUMBERS]
    if any(not c.url.startswith(gm.BASE_URL + "/") for c in chapters):
        raise SystemExit("Unexpected chapter URL")
    manga.title = "Goddess of Abundance and the Genius Rogue Apostle เทพีแห่งความอุดมสมบูรณ์กับอัครสาวกตัวแสบยอดอัจฉริยะ"
    manga.type_ = "MANHWA"
    notifier = gm.TelegramNotifier(gm.TELEGRAM_BOT_TOKEN, gm.TELEGRAM_CHAT_ID)
    ledger = notifier.delivery_ledger()
    keys = [event_key(ledger.item("card", URL, n, manga.title)) for n in NUMBERS]
    update = {"manga": manga, "new_chapters": chapters, "previous_chapter": "58",
              "is_bookmarked": gm.BookmarkManager(gm.BOOKMARKS_FILE).is_bookmarked(URL)}
    for _ in range(3):
        doc, ver = ledger.store.read()
        entries = doc["entries"]
        if all(entries.get(k, {}).get("status") == "accepted" for k in keys):
            print("[RECONCILED] Already accepted, skipped without sending")
            return
        for k in keys:
            entry = entries.get(k)
            if not entry or entry.get("status") != "unknown" or entry.get("claim_id") != EXPECTED_CLAIM:
                raise SystemExit("Prior claim no longer matches; refusing to reset")
            if entry.get("url") != URL or entry.get("scope") != ledger.scope:
                raise SystemExit("Prior delivery does not match the intended recipient or manga")
            entry["status"] = "rejected"
        if ledger.store.compare_and_set(doc, ver) is not None:
            break
        sleep(0.5)
    else:
        raise SystemExit("Ledger changed during reconciliation; no send")
    if not notifier.send_update(update):
        raise SystemExit("Telegram receipt unavailable; do not replay automatically")
    doc, _ = ledger.store.read()
    accepted = [doc["entries"][k] for k in keys]
    if any(x["status"] != "accepted" for x in accepted):
        raise SystemExit("Could not confirm both chapter receipts")
    print(f"[RECONCILED] Goddess of Abundance 59–60: accepted via {accepted[0]['method']}")
    if update["is_bookmarked"]:
        notifier.flush_favorites_summary()


if __name__ == "__main__":
    main()
