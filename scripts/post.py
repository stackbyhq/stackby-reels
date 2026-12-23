"""The posting robot (run by .github/workflows/post.yml).

For every queue item whose time has passed: fetch its files from the media branch, post the Reel to Instagram
(through a temporary public release), upload the Short (and the long-form video, if there is one) to YouTube,
add the first comment, then move the item to posted/ with the links, archive a permanent copy as a release,
send a Telegram alert and refresh the Google Sheets tracker. A platform that fails is retried on the next run
(up to MAX_ATTEMPTS); platforms that already succeeded are never posted twice.
"""
import json
import os
import subprocess
import sys
import traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import archive  # noqa: E402
import slot  # noqa: E402
import hosting  # noqa: E402
import post_instagram as IG  # noqa: E402
import post_youtube as YT  # noqa: E402
import telegram  # noqa: E402
from common import CHANNEL, MAX_ATTEMPTS, POSTED, QUEUE, ROOT, git_commit_push, iso, items, media_files, now, parse, post_meta, sh, write  # noqa: E402

PER_RUN = int(os.environ.get("POSTS_PER_RUN", "1"))  # one video per day


def due(kind=None):
    t = now()
    ok = [i for i in items(QUEUE) if i.get("status") in ("queued", "partial") and i.get("at") and parse(i["at"]) <= t and i.get("attempts", 0) < MAX_ATTEMPTS
          and (kind is None or i.get("kind", "reel") == kind)]
    return sorted(ok, key=lambda i: i["at"])


def old_reel_still_up(item):
    """A re-post waits until its earlier (badly timed) reel has been deleted from Instagram: move it a day on."""
    ig = item.get("platforms", {}).get("instagram", {})
    if ig.get("status") == "posted" or not ig.get("old_id"):
        return False
    try:
        if not IG.exists(ig["old_id"]):
            return False
    except Exception as e:  # can't tell: don't risk a double post, try again on the next run
        print(f"{item['name']}: could not check the earlier reel ({e}), not posting it now")
        return True
    import datetime as dt
    nxt = parse(item["at"])
    while nxt <= now():
        nxt += dt.timedelta(days=1)
    item["at"] = iso(nxt)
    write(os.path.join(QUEUE, f"{item['name']}.json"), item)
    telegram.send(f"⏸ {CHANNEL}: {item['title']} not reposted yet: its earlier reel is still on Instagram "
                  f"({ig.get('previous', {}).get('url')}). Delete it in the app; next try {item['at']}")
    git_commit_push(["queue"], f"waiting for old reel to be deleted: {item['name']} [skip ci]")
    return True


def latest_state(name):
    """The item as it is right now on origin/main (another run may have posted it since this checkout)."""
    subprocess.run(["git", "fetch", "-q", "origin", "main"], cwd=ROOT)
    for folder in ("posted", "queue"):
        r = subprocess.run(["git", "show", f"origin/main:{folder}/{name}.json"], cwd=ROOT, capture_output=True, text=True)
        if r.returncode == 0:
            return json.loads(r.stdout)
    return None


def posted_today(kind="reel"):
    """True if something of this kind already went up on Instagram in today's window (checked against origin/main too)."""
    subprocess.run(["git", "pull", "-q", "--ff-only", "origin", "main"], cwd=ROOT)
    start, _ = slot.window(kind=kind)
    for folder in (QUEUE, POSTED):
        for i in items(folder):
            ig = i.get("platforms", {}).get("instagram", {})
            if i.get("kind", "reel") == kind and ig.get("status") == "posted" and ig.get("posted_at") and parse(ig["posted_at"]) >= start:
                return True
    return False


def image_urls(item):
    from common import gh_repo
    return [f"https://raw.githubusercontent.com/{gh_repo()}/media/media/{item['name']}/{n}.jpg" for n in range(1, item.get("images", 1) + 1)]


def post_images(item):
    """An image post or carousel: Instagram only, straight from the public media branch."""
    meta = post_meta(item["name"])
    p = item["platforms"]
    item["attempts"] = item.get("attempts", 0) + 1
    try:
        res = IG.publish_images(image_urls(item), meta["caption"], meta.get("first_comment"))
        p["instagram"] = {"status": "posted", "posted_at": iso(now()), **res}
        item["status"] = "posted"
    except Exception as e:
        traceback.print_exc()
        p["instagram"] = {"status": "failed", "error": str(e)[:500], "failed_at": iso(now())}
        item["status"] = "failed" if item["attempts"] >= MAX_ATTEMPTS else "partial"
    item["updated_at"] = iso(now())
    return item, {}


def post_one(item):
    if item.get("kind", "reel") != "reel":
        return post_images(item)
    name = item["name"]
    meta = post_meta(name)
    files = media_files(name)
    if "reel.mp4" not in files:
        raise RuntimeError(f"media/{name}/reel.mp4 not found on the media branch")
    p = item["platforms"]
    item["attempts"] = item.get("attempts", 0) + 1
    old_ig = p.get("instagram", {}).get("old_id")
    for plat, run in (("instagram", lambda: post_ig(name, files, meta, old_ig, trial=bool(old_ig) and os.environ.get("TRIAL_REELS", "reposts") == "reposts")),
                      ("youtube_short", lambda: YT.upload(files["reel.mp4"], meta["yt_title"], meta.get("yt_description", meta["caption"]), meta.get("yt_tags"), short=True)),
                      ("youtube_long", lambda: YT.upload(files["landscape.mp4"], meta.get("yt_long_title", meta["yt_title"]), meta.get("yt_long_description", ""),
                                                         meta.get("yt_tags"), thumb=files.get("thumb.jpg"), short=False))):
        if plat not in p or p[plat].get("status") == "posted":
            continue
        fresh = latest_state(name)
        if fresh and fresh.get("platforms", {}).get(plat, {}).get("status") == "posted":
            print(f"{name}/{plat}: already posted by another run, skipping")
            p[plat] = fresh["platforms"][plat]
            continue
        try:
            res = run()
            p[plat] = {"status": "posted", "posted_at": iso(now()), **res}
        except Exception as e:  # keep going with the other platforms
            traceback.print_exc()
            p[plat] = {"status": "failed", "error": str(e)[:500], "failed_at": iso(now())}
    ok = all(v.get("status") == "posted" for v in p.values())
    login = [k for k, v in p.items() if v.get("status") == "failed" and "invalid_grant" in (v.get("error") or "")]
    if login and not ok:
        # an expired login is not the video's fault: park it instead of using up its retries
        item["attempts"] -= 1
        item["status"] = "hold"
        item["hold_reason"] = "YouTube login expired: renew YT_REFRESH_TOKEN (README, YouTube step 4), then re-queue"
    else:
        item["status"] = "posted" if ok else ("failed" if item["attempts"] >= MAX_ATTEMPTS else "partial")
    item["updated_at"] = iso(now())
    return item, files


def cover_url(name):
    """Instagram only applies a cover it can read as an image: GitHub release downloads are served as
    application/octet-stream and get ignored, so use the raw file on the (public) media branch, served as image/jpeg."""
    import requests
    from common import gh_repo
    url = f"https://raw.githubusercontent.com/{gh_repo()}/media/media/{name}/cover.jpg"
    try:
        r = requests.head(url, timeout=30, allow_redirects=True)
        if r.ok and r.headers.get("content-type", "").startswith("image/"):
            return url
        print(f"cover not reachable as an image ({r.status_code} {r.headers.get('content-type')}): {url}")
    except requests.RequestException as e:
        print("cover check failed:", e)
    return None


def post_ig(name, files, meta, old_id=None, trial=False):
    if old_id and IG.exists(old_id):
        # a re-post of a reel that went up at a bad time: never put it up twice
        raise RuntimeError(f"the earlier post of this reel ({old_id}) is still on Instagram: delete it in the app, it reposts on the next run")
    cover = cover_url(name) if files.get("cover.jpg") else None
    rel_id, urls, tag = hosting.host(name, {"video": files["reel.mp4"]})
    try:
        res = IG.publish_reel(urls["video"], meta["caption"], cover, meta.get("first_comment"), trial=trial)
        res["cover_url"] = cover
        return res
    finally:
        hosting.unhost(rel_id, tag)


def summary(item):
    lines = []
    for plat, v in item["platforms"].items():
        label = {"instagram": "Instagram", "youtube_short": "YouTube Short", "youtube_long": "YouTube video"}[plat]
        if plat == "instagram" and v.get("trial"):
            label = "Instagram (Trial Reel: shown to non-followers first)"
        if v.get("status") == "posted":
            extra = f" (goes public {v['publish_at']})" if v.get("publish_at") else (" (private: YouTube audit pending)" if v.get("privacy") == "private" else "")
            lines.append(f"✅ {label}: {v.get('url')}{extra}")
        else:
            lines.append(f"❌ {label}: {v.get('error', v.get('status'))}")
    return "\n".join(lines)


def main():
    branch = sh("git", "rev-parse", "--abbrev-ref", "HEAD")
    if branch != "main":
        print(f"not on main ({branch}): refusing to post")
        return
    kind = None
    if os.environ.get("FORCE_POST") != "true":
        kind = slot.current_kind()
        if not kind:
            print(f"outside the posting windows ({slot.SLOTS} IST): not posting")
            return
        if posted_today(kind):
            print(f"a {kind} post already went up in today's window: not posting another")
            return
    todo = [i for i in due(kind) if not old_reel_still_up(i)][:PER_RUN]
    if not todo:
        print("nothing due")
        return
    for item in todo:
        name = item["name"]
        files = {}
        try:
            item, files = post_one(item)
        except Exception as e:
            traceback.print_exc()
            item["attempts"] = item.get("attempts", 0) + 1
            item["status"] = "failed" if item["attempts"] >= MAX_ATTEMPTS else "partial"
            item["error"] = str(e)[:500]
        if item["status"] == "posted":
            try:
                item["archive"] = archive.archive(name, files)
            except Exception as e:
                print("archive warning:", e)
            write(os.path.join(POSTED, f"{name}.json"), item)
            os.remove(os.path.join(QUEUE, f"{name}.json"))
            telegram.send(f"✅ {CHANNEL} posted: {item['title']}\n\n{summary(item)}", video=files.get("reel.mp4"))
        else:
            write(os.path.join(QUEUE, f"{name}.json"), item)
            retry = {"partial": "will retry on the next run", "hold": item.get("hold_reason", "on hold")}.get(item["status"], "gave up after 3 attempts, fix and re-queue")
            telegram.send(f"❌ {CHANNEL}: problem posting {item['title']} ({retry})\n\n{summary(item) if 'platforms' in item else item.get('error')}")
        git_commit_push(["queue", "posted"], f"posted: {name} ({item['status']}) [skip ci]")
    try:
        import sheet_sync
        sheet_sync.run()
    except Exception as e:
        print("sheet sync skipped:", e)


if __name__ == "__main__":
    main()
