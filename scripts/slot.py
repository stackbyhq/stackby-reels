"""The daily posting slot and the guard that keeps posts out of the Indian night.

GitHub starts scheduled workflows anywhere from minutes to many hours late, so the workflow is started
often (every 30 minutes) and each run decides here what to do:
  * before the slot, and close enough to wait inside one job (WAIT_MAX)  -> sleep until the slot, then post
  * before the slot, but too early                                       -> stop; a later run will wait
  * inside the posting window (slot .. WINDOW_END)                        -> post now
  * too early                                                             -> sleep up to CHAIN_MAX, then hand over
Every run ends by starting the next one (chain), passing NOT_BEFORE so a window that was already served is
skipped: an image run at 17:30 hands over to a run that waits for the 20:30 reel, the reel run hands over to
one that sleeps towards tomorrow. Posts never go out outside a window.
Only one waiting run exists at a time (the workflow's concurrency group), and post.py posts at most one
video per IST day, so the extra runs cost nothing and can never cause a second post.

  python scripts/slot.py           prints go=true|false for $GITHUB_OUTPUT (sleeping first if needed)
"""
import datetime as dt
import os
import sys
import time

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
# kind -> (start, latest start), IST. Reels at 20:30 (= 10:00 ET / 7:00 PT); image posts and carousels at
# 17:30 (= 7:00 ET, India's commute home) on the days they are scheduled.
SLOTS = {"image": ("17:30", "19:00"), "reel": (os.environ.get("POST_SLOT_IST", "20:30"), os.environ.get("POST_WINDOW_END_IST", "22:30"))}
SLOT, WINDOW_END = SLOTS["reel"]
WAIT_MAX = dt.timedelta(hours=5, minutes=15)           # a job may run 6 h; keep room to post


def _at(day, hhmm):
    h, m = map(int, hhmm.split(":"))
    return dt.datetime.combine(day, dt.time(h, m), IST)


def window(t=None, kind="reel"):
    t = (t or dt.datetime.now(dt.timezone.utc)).astimezone(IST)
    a, b = SLOTS[kind]
    return _at(t.date(), a), _at(t.date(), b)


def current_kind(t=None):
    """The kind whose posting window is open right now, or None."""
    t = (t or dt.datetime.now(dt.timezone.utc)).astimezone(IST)
    for kind in SLOTS:
        start, end = window(t, kind)
        if start <= t <= end:
            return kind
    return None


def in_window(t=None):
    return current_kind(t) is not None


def today_ist(t=None):
    return (t or dt.datetime.now(dt.timezone.utc)).astimezone(IST).date()


CHAIN_MAX = dt.timedelta(hours=5, minutes=20)          # longest an "early" run sleeps before handing over


def not_before():
    v = os.environ.get("NOT_BEFORE", "").strip()
    return dt.datetime.fromisoformat(v.replace("Z", "+00:00")) if v else None


def windows(t):
    """(kind, start, end) for today, tomorrow and the day after, in time order."""
    t = t.astimezone(IST)
    out = []
    for d in range(3):
        day = t.date() + dt.timedelta(days=d)
        for k, (a, b) in SLOTS.items():
            out.append((k, _at(day, a), _at(day, b)))
    return sorted(out, key=lambda w: w[1])


def decide(t, nb=None):
    """now / wait / early. Windows that start before `nb` (already served by an earlier run) are skipped."""
    ok = [w for w in windows(t) if nb is None or w[1] >= nb]
    if any(start <= t <= end for _, start, end in ok):
        return ("now", dt.timedelta(0))
    ahead = min(start - t for _, start, _ in ok if start > t)
    return ("wait", ahead) if ahead <= WAIT_MAX else ("early", ahead)


def dispatch(nb):
    """Start the next run of this workflow (GitHub's own schedule is hours late, so each run hands over)."""
    import json
    import urllib.request
    repo, token = os.environ.get("GITHUB_REPOSITORY"), os.environ.get("DISPATCH_TOKEN")
    if not (repo and token):
        print("no repo/token: not chaining")
        return
    body = {"ref": "main", "inputs": {"not_before": nb.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if nb else ""}}
    req = urllib.request.Request(f"https://api.github.com/repos/{repo}/actions/workflows/post.yml/dispatches",
                                 data=json.dumps(body).encode(), method="POST",
                                 headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"})
    urllib.request.urlopen(req, timeout=30)
    print(f"next run started (skips windows before {body['inputs']['not_before'] or '-'})")


def chain():
    """Run last in every job: hand over to a fresh run. A window this run was in is marked as served."""
    t = dt.datetime.now(dt.timezone.utc)
    nb = not_before()
    for _, start, end in windows(t):
        if start <= t <= end:
            nb = end
    dispatch(nb)


def main():
    if sys.argv[1:] == ["chain"]:
        return chain()
    force = os.environ.get("FORCE_POST") == "true"
    out = os.environ.get("GITHUB_OUTPUT")
    t = dt.datetime.now(dt.timezone.utc)
    what, wait = ("now", dt.timedelta(0)) if force else decide(t, not_before())
    print(f"now {t.astimezone(IST):%d %b %H:%M} IST, slots {SLOTS} -> {what}"
          + (f" ({wait})" if wait else "") + (" [forced by manual run]" if force else ""))
    if what == "early":   # sleep until the slot is within reach, then the chain step hands over
        nap = min(wait - WAIT_MAX + dt.timedelta(minutes=1), CHAIN_MAX)
        print(f"sleeping {nap} before handing over")
        time.sleep(nap.total_seconds())
    if what == "wait":
        time.sleep(wait.total_seconds())
        print(f"slot reached at {dt.datetime.now(IST):%H:%M:%S} IST")
    go = what in ("wait", "now")
    if out:
        with open(out, "a") as f:
            f.write(f"go={'true' if go else 'false'}\n")
    else:
        print("go =", go)


if __name__ == "__main__":
    sys.exit(main())
