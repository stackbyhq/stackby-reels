"""Instagram Reels through either Meta login type, picked from the token itself:
  IGAA… token -> Instagram API with Instagram Login   (graph.instagram.com)
  EAA…  token -> Instagram API with Facebook Login    (graph.facebook.com; the Instagram professional account
                 must be linked to a Facebook Page the token can see, or set IG_USER_ID)
The container -> publish -> comment flow is the same on both."""
import json
import os
import time

import requests


def fb_login():
    return not os.environ.get("IG_ACCESS_TOKEN", "").startswith("IG")


def api(ver="v21.0"):
    return f"https://graph.facebook.com/{ver}" if fb_login() else f"https://graph.instagram.com/{ver}"


TRIAL_VER = "v24.0"  # trial_params (Trial Reels) arrived in the Dec 2025 API update


def _req(method, path, _ver="v21.0", **params):
    params["access_token"] = os.environ["IG_ACCESS_TOKEN"]
    r = requests.request(method, f"{api(_ver)}/{path}", params=params if method == "GET" else None, data=params if method != "GET" else None, timeout=120)
    j = r.json() if r.text else {}
    if r.status_code >= 400 or "error" in j:
        err = j.get("error", {})
        raise RuntimeError(f"Instagram {path}: {err.get('message', r.text[:300])} (code {err.get('code')}, sub {err.get('error_subcode')})")
    return j


def account():
    """-> {"user_id": Instagram professional account id, "username": …}"""
    if not fb_login():
        return _req("GET", "me", fields="user_id,username")
    if os.environ.get("IG_USER_ID"):
        me = _req("GET", os.environ["IG_USER_ID"], fields="id,username")
        return {"user_id": me["id"], "username": me.get("username")}
    pages = _req("GET", "me/accounts", fields="name,instagram_business_account{id,username}").get("data", [])
    for pg in pages:
        ig = pg.get("instagram_business_account")
        if ig:
            return {"user_id": ig["id"], "username": ig.get("username"), "page": pg.get("name")}
    raise RuntimeError("No Instagram professional account found. " + diagnose(pages))


NEEDED_FB = ("instagram_basic", "instagram_content_publish", "instagram_manage_comments", "instagram_manage_insights", "pages_show_list", "pages_read_engagement")


def diagnose(pages=None):
    """Explain why a Facebook-login token can't reach the Instagram account."""
    try:
        perms = {p["permission"] for p in _req("GET", "me/permissions").get("data", []) if p.get("status") == "granted"}
    except RuntimeError as e:
        return f"(could not read token permissions: {e})"
    missing = [p for p in NEEDED_FB if p not in perms]
    who = _req("GET", "me", fields="id,name")
    names = ", ".join(pg.get("name", "?") for pg in (pages or [])) or "none"
    tips = []
    if missing:
        tips.append(f"token is missing permissions: {', '.join(missing)} (regenerate it with these ticked)")
    if not pages:
        tips.append("the token sees no Facebook Pages: when generating it, select the Stackby Page in the 'choose Pages' step")
    else:
        tips.append(f"Pages visible to the token ({names}) have no Instagram linked: Page → Settings → Linked accounts → Instagram → Connect")
    return f"Token belongs to {who.get('name')} ({who.get('id')}); granted: {', '.join(sorted(perms)) or 'none'}. Fix: " + "; ".join(tips)


def _norm(s):
    return " ".join((s or "").split())


def exists(media_id):
    """False once a reel has been deleted from the account (Instagram answers code 100 for a missing id)."""
    try:
        _req("GET", media_id, fields="id")
        return True
    except RuntimeError as e:
        if "(code 100," in str(e):
            return False
        raise


def find_recent(caption, days=3):
    """A reel on the account with this exact caption, posted in the last few days (guards against double posting)."""
    import datetime as dt
    me = account()
    cutoff = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days)
    for m in _req("GET", f"{me['user_id']}/media", fields="id,caption,permalink,timestamp", limit=25).get("data", []):
        ts = dt.datetime.strptime(m["timestamp"], "%Y-%m-%dT%H:%M:%S%z")
        if ts >= cutoff and _norm(m.get("caption")) == _norm(caption):
            return {"id": m["id"], "url": m.get("permalink"), "username": me.get("username"), "comment_error": None, "deduped": True}
    return None


def _wait(container, wait=600):
    t0 = time.time()
    while True:
        st = _req("GET", container, fields="status_code,status")
        if st.get("status_code") == "FINISHED":
            return
        if st.get("status_code") in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"Instagram container {st.get('status_code')}: {st.get('status', '')}")
        if time.time() - t0 > wait:
            raise RuntimeError("Instagram processing timed out")
        time.sleep(5)


def _publish(uid, me, container, first_comment):
    media_id = _req("POST", f"{uid}/media_publish", creation_id=container)["id"]
    info = _req("GET", media_id, fields="permalink,timestamp")
    comment_error = None
    if first_comment:
        try:
            _req("POST", f"{media_id}/comments", message=first_comment)
        except RuntimeError as e:  # the post is live; a failed comment is reported, not fatal
            comment_error = str(e)
    return {"id": media_id, "url": info.get("permalink"), "username": me.get("username"), "comment_error": comment_error}


def publish_images(image_urls, caption, first_comment=None):
    """One image -> a feed post; 2-10 images -> a carousel. Images must be public JPEGs (4:5 works best)."""
    existing = find_recent(caption)
    if existing:
        print("Instagram: this post is already on the account, not posting again:", existing["url"])
        return existing
    me = account()
    uid = me["user_id"]
    if len(image_urls) == 1:
        container = _req("POST", f"{uid}/media", image_url=image_urls[0], caption=caption)["id"]
    else:
        kids = []
        for u in image_urls[:10]:
            kid = _req("POST", f"{uid}/media", image_url=u, is_carousel_item="true")["id"]
            _wait(kid, 300)
            kids.append(kid)
        container = _req("POST", f"{uid}/media", media_type="CAROUSEL", children=",".join(kids), caption=caption)["id"]
    _wait(container, 300)
    return _publish(uid, me, container, first_comment)


def publish_reel(video_url, caption, cover_url=None, first_comment=None, wait=600, trial=False):
    """Create a REELS container, wait until Instagram has processed it, publish, then comment.
    trial=True posts it as a Trial Reel (shown to non-followers first; Instagram moves it to the profile
    and followers by itself if it performs well). If Instagram refuses a trial, it posts as a normal reel."""
    existing = find_recent(caption)
    if existing:
        print("Instagram: this reel is already on the account, not posting again:", existing["url"])
        return existing
    me = account()
    uid = me["user_id"]
    params = {"media_type": "REELS", "video_url": video_url, "caption": caption, "share_to_feed": "true"}
    if cover_url:
        params["cover_url"] = cover_url
    trial_error = None
    if trial:
        try:
            container = _req("POST", f"{uid}/media", _ver=TRIAL_VER, trial_params=json.dumps({"graduation_strategy": "SS_PERFORMANCE"}), **params)["id"]
        except RuntimeError as e:
            trial_error = str(e)[:300]
            print("Trial Reel refused, posting as a normal reel:", trial_error)
            trial = False
    if not trial:
        container = _req("POST", f"{uid}/media", **params)["id"]
    _wait(container, wait)
    res = _publish(uid, me, container, first_comment)
    res["trial"] = trial
    if trial_error:
        res["trial_error"] = trial_error
    return res


def insights(media_id):
    """Views/likes/comments/shares/saves for one reel (missing metrics are skipped)."""
    out = {}
    for metric in ("views", "reach", "likes", "comments", "shares", "saved"):
        try:
            d = _req("GET", f"{media_id}/insights", metric=metric)
            out[metric] = d["data"][0]["values"][0]["value"]
        except (RuntimeError, KeyError, IndexError):
            pass
    return out


def refresh_token():
    """Fresh 60-day token, or (None, None) when the token never expires. Facebook Login tokens need the app's ID and secret (FB_APP_ID, FB_APP_SECRET)."""
    tok = os.environ["IG_ACCESS_TOKEN"]
    if fb_login():
        if not (os.environ.get("FB_APP_ID") and os.environ.get("FB_APP_SECRET")):
            raise RuntimeError("Facebook-login token: add the FB_APP_ID and FB_APP_SECRET secrets (Meta app → App settings → Basic) so it can be renewed")
        dbg = requests.get("https://graph.facebook.com/v21.0/debug_token", params={"input_token": tok,
                           "access_token": f"{os.environ['FB_APP_ID']}|{os.environ['FB_APP_SECRET']}"}, timeout=60).json().get("data", {})
        if dbg.get("is_valid") and dbg.get("expires_at") == 0:
            return None, None  # system-user token that never expires: nothing to renew
        r = requests.get("https://graph.facebook.com/v21.0/oauth/access_token", params={"grant_type": "fb_exchange_token", "client_id": os.environ["FB_APP_ID"],
                         "client_secret": os.environ["FB_APP_SECRET"], "fb_exchange_token": tok}, timeout=60)
    else:
        r = requests.get("https://graph.instagram.com/refresh_access_token", params={"grant_type": "ig_refresh_token", "access_token": tok}, timeout=60)
    j = r.json()
    if "access_token" not in j:
        raise RuntimeError(f"Instagram token refresh failed: {j}")
    return j["access_token"], j.get("expires_in")
