"""Take reels off Instagram (they went up at bad times) and put them back in the queue to be posted again.

  python scripts/delete_ig.py 03-textile-erp 24-zite-vs-stackby ...

For each name: read its last Instagram numbers, delete the Reel through the Instagram API, then set the item's
Instagram status back to pending (keeping the old id, link and numbers under "previous") and mark the item
queued for its "at" slot. YouTube parts that are already posted are left alone. Run by delete-reels.yml.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import post_instagram as IG  # noqa: E402
import telegram  # noqa: E402
from common import CHANNEL, POSTED, QUEUE, git_commit_push, iso, now, parse, read, write  # noqa: E402


def find(name):
    for folder in (QUEUE, POSTED):
        p = os.path.join(folder, f"{name}.json")
        if os.path.exists(p):
            return p
    return None


def main(names):
    done, failed = [], []
    for name in names:
        path = find(name)
        if not path:
            failed.append(f"{name}: not found"); continue
        item = read(path)
        ig = item.get("platforms", {}).get("instagram", {})
        if ig.get("status") != "posted" or not ig.get("id"):
            failed.append(f"{name}: not on Instagram"); continue
        if not item.get("at") or parse(item["at"]) <= now():
            failed.append(f"{name}: give it a future 'at' slot first"); continue
        stats = None
        try:
            stats = IG.insights(ig["id"])
        except Exception as e:
            print(f"{name}: insights skipped: {e}")
        try:
            IG._req("DELETE", ig["id"])
        except Exception as e:
            failed.append(f"{name}: {e}"); continue
        prev = {k: ig.get(k) for k in ("id", "url", "posted_at")}
        prev.update({"deleted_at": iso(now()), "stats": stats})
        item["platforms"]["instagram"] = {"status": "pending", "previous": prev}
        item.update(status="queued", attempts=0, requeued_at=iso(now()))
        item.pop("hold_reason", None)
        item.pop("error", None)
        write(os.path.join(QUEUE, f"{name}.json"), item)
        if path.startswith(POSTED):
            os.remove(path)
        done.append(f"{name} ({(stats or {}).get('views', '?')} views) -> reposts {item['at']}")
        print("deleted:", done[-1])
        git_commit_push(["queue", "posted"], f"deleted from Instagram, re-queued: {name} [skip ci]")
    msg = f"🗑 {CHANNEL}: removed {len(done)} reels from Instagram and re-queued them for 19:00 IST"
    if done:
        msg += "\n" + "\n".join(done)
    if failed:
        msg += "\n\n❌ not removed:\n" + "\n".join(failed)
    print(msg)
    telegram.send(msg)
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main([n.strip() for a in sys.argv[1:] for n in a.replace(",", " ").split() if n.strip()])
