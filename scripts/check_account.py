"""Report: which earlier (deleted) reels are still on Instagram, what is on the grid now, and whether every queued
reel has a cover Instagram can read. Run by account-check.yml (manual)."""
import os
import sys

import requests

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import post_instagram as IG  # noqa: E402
from common import QUEUE, gh_repo, items  # noqa: E402

q = sorted(items(QUEUE), key=lambda i: i.get("at", ""))
still = [i["name"] for i in q if i["platforms"].get("instagram", {}).get("old_id") and IG.exists(i["platforms"]["instagram"]["old_id"])]
print(f"OLD REELS STILL ON INSTAGRAM: {len(still)}", *still, sep="\n  ")
me = IG.account()
media = IG._req("GET", f"{me['user_id']}/media", fields="id,media_type,media_product_type,timestamp,permalink,caption", limit=50).get("data", [])
print(f"\nON THE ACCOUNT NOW ({me.get('username')}): {len(media)} posts")
for m in media:
    print(" ", m["timestamp"][:16], m.get("media_product_type"), m.get("permalink"), (m.get("caption") or "").split("\n")[0][:60])
bad = []
for i in q:
    url = f"https://raw.githubusercontent.com/{gh_repo()}/media/media/{i['name']}/cover.jpg"
    r = requests.head(url, timeout=30, allow_redirects=True)
    if not (r.ok and r.headers.get("content-type", "").startswith("image/")):
        bad.append(f"{i['name']}: {r.status_code} {r.headers.get('content-type')}")
print(f"\nCOVERS NOT READABLE: {len(bad)}", *bad, sep="\n  ")
