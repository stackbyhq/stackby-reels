"""Take reels off Instagram (they went up at bad times) and queue them to be posted again at their new slot.

  python scripts/delete_ig.py 03-textile-erp 24-zite-vs-stackby ...

For each name: save its last Instagram numbers, try to delete the Reel through the API (this needs Meta's
content-delete permission; without it the Reel has to be deleted in the Instagram app), then set Instagram back
to pending with old_id = the earlier post. post.py only reposts once old_id is gone from the account, so a
reel can never be on Instagram twice. YouTube parts that are already posted are left alone. Run by delete-reels.yml.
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
    token = bool(os.environ.get("IG_ACCESS_TOKEN"))
    deleted, manual, failed = [], [], []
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
        stats, gone = item.get("stats", {}).get("instagram"), False
        if token:
            try:
                stats = IG.insights(ig["id"]) or stats
            except Exception as e:
                print(f"{name}: insights skipped: {e}")
            try:
                IG._req("DELETE", ig["id"])
                gone = True
            except Exception as e:
                print(f"{name}: API delete not possible ({e})")
                gone = not IG.exists(ig["id"])
        prev = {k: ig.get(k) for k in ("id", "url", "posted_at")}
        prev.update({"requeued_at": iso(now()), "stats": stats, "deleted_by_api": gone})
        item["platforms"]["instagram"] = {"status": "pending", "old_id": ig["id"], "previous": prev}
        item.update(status="queued", attempts=0)
        for k in ("hold_reason", "error"):
            item.pop(k, None)
        write(os.path.join(QUEUE, f"{name}.json"), item)
        if os.path.abspath(path).startswith(os.path.abspath(POSTED)):
            os.remove(path)
        (deleted if gone else manual).append(f"{name}: {ig.get('url')} -> reposts {item['at'][:10]} 19:00 IST")
    git_commit_push(["queue", "posted"], f"re-queued for 19:00 IST: {len(deleted) + len(manual)} reels [skip ci]")
    msg = f"🔁 {CHANNEL}: {len(deleted) + len(manual)} badly timed reels re-queued for 19:00 IST"
    if deleted:
        msg += "\n\nRemoved from Instagram:\n" + "\n".join(deleted)
    if manual:
        msg += "\n\nDelete these in the Instagram app (each reposts on its date only once it is gone):\n" + "\n".join(manual)
    if failed:
        msg += "\n\n❌ skipped:\n" + "\n".join(failed)
    print(msg)
    if token:
        telegram.send(msg)


if __name__ == "__main__":
    main([n.strip() for a in sys.argv[1:] for n in a.replace(",", " ").split() if n.strip()])
