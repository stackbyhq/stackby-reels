"""Renew the YouTube login without a terminal (run by .github/workflows/yt-reauth.yml).

Step 1 (no code): sends the owner a Google sign-in link on Telegram.
Step 2 (code = the address of the page Google sends you to after "Allow", or just its code): swaps the one-time
code for a refresh token, saves it straight into the YT_REFRESH_TOKEN secret, and checks the channel.
The refresh token is never printed."""
import os
import sys
import urllib.parse

import requests

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import telegram  # noqa: E402
from refresh_ig_token import save_secret  # noqa: E402

REDIRECT = "http://127.0.0.1:8765"
SCOPES = "https://www.googleapis.com/auth/youtube.upload https://www.googleapis.com/auth/youtube.readonly"
cid, csec = os.environ["YT_CLIENT_ID"], os.environ["YT_CLIENT_SECRET"]


def link():
    url = "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode({
        "client_id": cid, "redirect_uri": REDIRECT, "response_type": "code", "scope": SCOPES,
        "access_type": "offline", "prompt": "consent select_account"})
    ok = telegram.send("🔑 YouTube sign-in for the Stackby reels robot:\n\n1. Open this link, pick the account that owns "
                       "the Stackby channel, choose the Stackby channel, then Allow.\n2. The next page will say it can't "
                       "connect. That's expected: copy its full address (starts with http://127.0.0.1:8765/?...code=).\n"
                       "3. GitHub → Actions → yt-reauth → Run workflow → paste it into 'code'.\n\n" + url)
    print("sign-in link sent on Telegram" if ok is not False else "could not send the link on Telegram")


def finish(raw):
    code = urllib.parse.parse_qs(urllib.parse.urlparse(raw).query).get("code", [raw])[0].strip()
    print(f"::add-mask::{code}")
    j = requests.post("https://oauth2.googleapis.com/token", data={"client_id": cid, "client_secret": csec, "code": code,
                      "redirect_uri": REDIRECT, "grant_type": "authorization_code"}, timeout=60).json()
    rt = j.get("refresh_token")
    if not rt:
        sys.exit(f"Google did not return a refresh token: {j.get('error')} {j.get('error_description', '')}. "
                 "Run step 1 again for a fresh link (codes expire after a few minutes).")
    print(f"::add-mask::{rt}")
    ch = requests.get("https://www.googleapis.com/youtube/v3/channels?part=snippet&mine=true",
                      headers={"Authorization": f"Bearer {j['access_token']}"}, timeout=60).json()
    name = (ch.get("items") or [{}])[0].get("snippet", {}).get("title", "?")
    try:
        save_secret("YT_REFRESH_TOKEN", rt)
        msg = f"✅ YouTube login renewed for channel: {name}. Saved to the YT_REFRESH_TOKEN secret."
    except Exception as e:  # token can't write secrets: hand it to the owner privately instead
        telegram.send(f"YouTube token (save it as the GitHub secret YT_REFRESH_TOKEN, then delete this message):\n{rt}")
        msg = f"⚠️ Channel {name} authorised, but saving the secret failed ({str(e)[:120]}). The token was sent on Telegram."
    print(msg)
    telegram.send(msg)


if __name__ == "__main__":
    c = os.environ.get("CODE", "").strip()
    finish(c) if c else link()
