# How SignalIQ scores a capture

This document describes exactly how SignalIQ turns captured traffic into the
numbers on the dashboard. Every rule below is taken from the code; the file
and constant names are given so you can check or change them.

SignalIQ's scores are **deterministic rule checks**. There is no machine
learning and no AI in the scoring. The same capture always gives the same
result.

---

## 1. What gets scored

Scoring only uses two kinds of traffic:

| Traffic | Where it is read | Needed for scores? |
|---|---|---|
| **OpenRTB bid requests**: JSON bodies with an `imp` array (sent by apps, CTV players, SSPs) | `signaliq/validators/openrtb.py` | Yes |
| **VAST responses**: XML bodies containing `<VAST>`, plus SSAI endpoints | `signaliq/validators/vast.py` | Yes |

Browser header bidding and display ads usually run inside the browser or
iframes, so the bodies that the rules need are not visible. In that case the
capture is **not scored**. Each score shows **N/A** instead of a number.

### Three states a capture can be in

| State | Condition (`signaliq/audit.py`) | What the dashboard shows |
|---|---|---|
| **No ad traffic** | No OpenRTB, VAST, SSAI, display, header-bidding, or other ad requests | All scores N/A. Revenue risk $0 with the reason "No ad traffic captured". |
| **Ad traffic, not scorable** | Ad requests exist, but none has an OpenRTB or VAST body | Scores N/A. Reason: nothing to validate. |
| **Scored** | At least one OpenRTB or VAST/SSAI body was validated | Signal Quality, Monetization Readiness, and Revenue Risk are calculated. |

A capture with N/A scores is **not a clean result**. It means nothing could be checked.

---

## 2. The compliance checks (what can be flagged)

Each check produces one *issue* with a field path, a severity, the value seen
(`actual`), the value expected, and the request IDs it appeared in.

### OpenRTB bid requests

| Field | Severity | Flagged when |
|---|---|---|
| `app.bundle` | Critical | The request is app/CTV (has an `app` object) and the bundle is empty |
| `device.ifa` | Critical | App/CTV request and the advertising ID is missing, all zeros, or not a valid ID (valid = a UUID, or at least 16 characters) |
| `regs.ext.gdpr` | Medium | GDPR flag present but not 0 or 1 |
| `user.ext.consent` | Critical | GDPR = 1 and the TCF consent string is empty or malformed (must be 20+ characters of base64url) |
| `source.ext.schain` | High | Supply-chain object missing |
| `user.ext.eids` | High | No identity (EID) entries |
| `device.make` | High | Missing |
| `device.model` | High | Missing |
| `device.os` | Medium | Missing |
| `device.ua/device.ip` | High | Either the user agent or the IP is missing |
| `regs.ext.us_privacy/regs.ext.gdpr` | Medium | Neither privacy signal is present |

### VAST and SSAI responses

| Field | Severity | Flagged when |
|---|---|---|
| `VAST.Error` | Critical | The response has an `<Error>` beacon and no `<Ad>` |
| `VAST.Ad` | High | No `<Ad>` at all (no-fill) |
| `InLine.Impression` | Critical | No non-empty `<Impression>` URL (impressions can't be billed) |
| `InLine.Creatives.MediaFile` | Critical | No `<MediaFile>` with an http(s) URL (nothing can play) |
| `InLine.Creatives.MediaFile.dimensions` | Medium | Every usable MediaFile lacks width or height |
| `Linear.TrackingEvents` | High | Missing one of: start, firstQuartile, midpoint, thirdQuartile, complete |

### Merging

The same field found in many requests becomes **one** issue. Its request IDs
are combined. So a problem that appears on 500 requests deducts points once,
not 500 times. The issue list shows up to six request IDs per issue.

---

## 3. Signal Quality score

Starts at **100** and subtracts a deduction for each unique issue. The score
is floored at **0**.

**Specific deductions** (`SIGNAL_DEDUCTIONS` in `signaliq/scoring.py`):

| Field | Points |
|---|---|
| `device.ifa` | 30 |
| `app.bundle` | 25 |
| `InLine.Creatives.MediaFile` | 25 |
| `source.ext.schain` | 20 |
| `InLine.Impression` | 20 |
| `user.ext.eids` | 15 |
| `device.ua/device.ip` | 10 |
| `regs.ext.us_privacy/regs.ext.gdpr` | 5 |

**Fallback for any other field**, by severity: Critical 15, High 8, Medium 3, Low 1.

Example: a capture with a missing IFA (30), missing schain (20), and missing
EIDs (15) scores 100 − 65 = **35**.

---

## 4. Monetization Readiness score

Also starts at **100**, floored at **0**. It uses a different table, because
it asks a different question: *will this inventory actually get paid bids and
fill?*

**Specific deductions** (`MONETIZATION_DEDUCTIONS`):

| Field | Points |
|---|---|
| `device.ifa` | 40 |
| `app.bundle` | 40 |
| `InLine.Creatives.MediaFile` | 40 |
| `InLine.Impression` | 30 |
| `VAST.Ad` | 20 |

**Fallback by severity:** Critical 20, High 10, Medium 4, Low 2.

Schain, EIDs, and device fields do not affect this score. They affect Signal
Quality, because they change bid density rather than blocking a bid outright.

---

## 5. Daily Revenue Risk

This is an **estimate, not a measured loss**. SignalIQ does not see your
revenue. It multiplies your baseline by a fixed percentage based on the
**worst** severity found (`_revenue_risk` in `signaliq/scoring.py`):

| Worst severity present | Share of baseline at risk | Stated reason |
|---|---|---|
| Critical | 75% | Monetization blocked on affected traffic |
| High | 35% | Bid density reduced (missing schain or identity) |
| Medium | 10% | Medium-severity signal gaps only |
| None | 0% | No compliance issues |

The baseline defaults to **$5,000 per day** and can be set in the form or with
`baseline_daily_revenue`. Use your real daily revenue for a meaningful number.
Revenue risk does not add up across issues. Only the single worst severity
counts.

---

## 6. Other outputs

- **Vendors detected**: counts requests whose host matches a known vendor
  (`signaliq/vendors.py`). A longer domain match wins, so `cm.g.doubleclick.net`
  is identity sync rather than Google Ad Manager. This is participation
  frequency only. It is not bid price, win rate, or auction data.
- **Audience & identity profile**: the most common value of each field across
  OpenRTB requests (app, device, geo, IFA, identity providers, consent).
- **Video ad positions** (`signaliq/video_ads.py`): each ad request is labeled
  pre-, mid-, or post-roll, with a confidence level:
  - *certain*: listed in the VMAP schedule
  - *high*: named in the request URL (for example `vpos=preroll`)
  - *medium*: inferred from where the video was when the request fired
  - *low*: a guess (the first request of the session, or unknown)
- **Root Cause Analysis**: a fixed set of text templates in `signaliq/audit.py`.
  The first template whose trigger matches is used, in this order: consent
  (CMP not ready), missing IFA or bundle, VAST errors, VAST no-fill, then other
  signal gaps. It explains likely causes and suggests fixes. It is rule-based,
  not generated by AI.

---

## 7. Limits you should know about

- **Browser-side ad delivery is mostly unscored.** Header bidding and GAM
  auctions run server-side or in iframes, so the bid bodies are not visible.
  Scores for those pages are N/A by design.
- **Scores check presence and format, not correctness.** SignalIQ confirms a
  consent string is present and well-formed, not that it is valid for the
  user's choices. It confirms an IFA is present, not that it belongs to the
  device.
- **Thresholds are judgment calls.** The point values are reasoned defaults,
  not industry standards. Change them in `scoring.py` to match your own
  tolerances.
- **A capture covers only what was visited and how long.** Mid-roll and
  post-roll ads only appear if the video was played far enough.
- **Mobile/CTV capture can be affected by certificate pinning.** If an app
  pins its certificates, the ad calls can't be read. `diagnose_capture` flags
  this.
