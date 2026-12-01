# SignalIQ: changes in this version

## Security (fixed)
- **Local file reads and internal-network access.** `/api/replay`, the capture
  endpoint, and creative downloads could fetch `file://`, localhost, private
  networks, and cloud metadata addresses. All of these now go through
  `signaliq/safety.py`: only http(s), public addresses only, and each redirect
  is re-checked.
- **Browser requests.** During a capture, every request the page makes to a
  private address is aborted. Ads and iframes can't reach the server's network.
- **Login required for network access.** The server refuses to listen on a
  public address unless `SIGNALIQ_USER` and `SIGNALIQ_PASS` are set.
- **Mobile/CTV proxy is off by default.** It opens a proxy on the network, so
  it needs `SIGNALIQ_ENABLE_PROXY=1`.

## Correctness (fixed)
- **Crash on malformed traffic.** One request with an unexpected shape (for
  example `device` as a string) broke the whole session view. Each request is
  now read defensively and skipped if it can't be parsed.
- **Classifier false positives.** Any URL containing `/bid` was treated as
  OpenRTB, which caught shop pages like `/bidding/` and BidSwitch hosts. Now
  only whole path segments match.
- **Dead vendor entry removed** (`yahoo.com/ads` could never match, because
  matching is on hostnames).
- **Session ID collisions.** IDs were derived from `hash() % 100000`, so two
  captures could overwrite each other. IDs are now random.
- **Browser identity.** The user agent and client hints claimed Windows on every
  machine, which mismatched a Linux server. They now match the real OS.
- **Report label.** "AI Root Cause Analysis" is now "Root Cause Analysis".
  The RCA is rule-based.

## Housekeeping
- `.dockerignore` added, so the image no longer includes the Windows `.venv`,
  `.git`, or local sessions.
- `sessions/.gitkeep` restored.
- `SCORING.md` added: the full scoring method, with rules and point values.
- `tests/test_siq.py` added: 24 regression tests.
- READMEs updated with settings, safety checks, and deployment steps.

## Tested
- All 24 tests pass (`pip install pytest httpx`, then `pytest tests`).
- The bundled sample produces the same scores as before (Signal Quality 0,
  Monetization 0, risk $3,750).
- A full capture job runs end to end, with the browser step stubbed.
- The mitmproxy start and stop cycle works.

## Not tested here (please check on your machine)
- **Real browser captures**: consent handling, login, scrolling, video
  playback, and the browser request guard. Needs Chromium and internet access.
- **Docker build**: no Docker daemon was available. Run `docker build -t signaliq .`.
- **Mobile/CTV capture** on a real device.

## Known remaining items
- `video_ads.py` is not yet in git. Run `git add signaliq/video_ads.py` before
  committing. The server needs it.
- `signaliq/bid_analysis.py` appears in your local folder but not in the zip.
  I didn't touch it, so merge it separately if you need it.
- If a capture fails partway, its temporary video folder isn't deleted. Minor.
- Some unused imports remain. Cosmetic.
- Rotate the `SIGNALIQ_PASS` value you showed in the screenshot.
