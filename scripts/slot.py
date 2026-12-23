"""The daily posting slot and the guard that keeps posts out of the Indian night.

GitHub starts scheduled workflows anywhere from minutes to many hours late, so the workflow is started
often (every 30 minutes) and each run decides here what to do:
  * before the slot, and close enough to wait inside one job (WAIT_MAX)  -> sleep until the slot, then post
  * before the slot, but too early                                       -> stop; a later run will wait
  * inside the posting window (slot .. WINDOW_END)                        -> post now
  * after the window (night / next morning)                               -> never post; wait for tomorrow
Only one waiting run exists at a time (the workflow's concurrency group), and post.py posts at most one
video per IST day, so the extra runs cost nothing and can never cause a second post.

  python scripts/slot.py           prints go=true|false for $GITHUB_OUTPUT (sleeping first if needed)
"""
import datetime as dt
import os
import sys
import time

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
SLOT = os.environ.get("POST_SLOT_IST", "19:00")        # daily posting time, IST
WINDOW_END = os.environ.get("POST_WINDOW_END_IST", "21:00")  # latest time a late run may still post, IST
WAIT_MAX = dt.timedelta(hours=5, minutes=15)           # a job may run 6 h; keep room to post


def _at(day, hhmm):
    h, m = map(int, hhmm.split(":"))
    return dt.datetime.combine(day, dt.time(h, m), IST)


def window(t=None):
    t = (t or dt.datetime.now(dt.timezone.utc)).astimezone(IST)
    return _at(t.date(), SLOT), _at(t.date(), WINDOW_END)


def in_window(t=None):
    start, end = window(t)
    t = (t or dt.datetime.now(dt.timezone.utc)).astimezone(IST)
    return start <= t <= end


def today_ist(t=None):
    return (t or dt.datetime.now(dt.timezone.utc)).astimezone(IST).date()


def decide(t):
    start, end = window(t)
    t = t.astimezone(IST)
    if t < start:
        wait = start - t
        return ("wait", wait) if wait <= WAIT_MAX else ("early", wait)
    if t <= end:
        return ("now", dt.timedelta(0))
    return ("late", dt.timedelta(0))


def main():
    force = os.environ.get("FORCE_POST") == "true"
    out = os.environ.get("GITHUB_OUTPUT")
    t = dt.datetime.now(dt.timezone.utc)
    what, wait = ("now", dt.timedelta(0)) if force else decide(t)
    print(f"now {t.astimezone(IST):%d %b %H:%M} IST, slot {SLOT} IST, window until {WINDOW_END} IST -> {what}"
          + (f" ({wait})" if wait else "") + (" [forced by manual run]" if force else ""))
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
