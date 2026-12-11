#!/usr/bin/env python3
"""
小红书爆款雷达 · Sync
---------------------
Pulls 小红书 notes through the no-login Apify actor
memo23/xiaohongshu-all-in-one-scraper and UPSERTS the standout ones into the
Supabase `posts` table. Two kinds of source, both listed in the `competitors`
table:

  tracker = 'XHS'  a competitor account (profile link or 24-character user ID)
                   -> follower count + that account's latest notes
  tracker = 'KW'   a search keyword (e.g. 满家乐)
                   -> the most-liked notes for that search, from any account

One Apify run per source. Apify's free plan returns at most 20 notes per run
for this actor, so per-source runs (15 notes each by default) stay inside it.

Account notes are judged against the account ITSELF (same rule as the IG
radar). A note is kept when it clears a noise floor AND passes ANY of:
  1. engagement rate (likes + saves + comments) / followers >= MIN_ER
  2. comments >= MIN_COMMENTS
  3. engagement >= OUTLIER_X x the account's own median engagement
plus every account's best TOP_N_PER_COMP notes, capped at MAX_PER_COMP.
Keyword notes are already the top search results: each keyword keeps its best
KW_KEEP notes above the noise floor.

Authors that keep turning up in keyword results are added to `competitors`
as un-ticked suggestions (notes = 系统推荐 ...), like the IG radar does.

Upsert never touches status / transcript / ai_breakdown / my_script, so work
done on a row is kept. engagement_rate, viral_score and engagement are
generated columns and are never written.

Env (required): APIFY_TOKEN, SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY
Env (tuning, all optional, GitHub Actions *Variables*):
  NOTES_PER_ACCOUNT (15)  KW_RESULTS (10)  KW_SORT (mostLiked)
  KW_TIME (halfYear)  KW_KEEP (10)  MIN_ER (0.02)  MIN_COMMENTS (10)
  MIN_ENGAGE (10)  OUTLIER_X (1.5)  TOP_N_PER_COMP (3)  MAX_PER_COMP (15)
  DAYS_BACK (120)  MAX_ROWS (2500)  PARALLEL_RUNS (4)
  KW_FRESH_RESULTS (10, 0 = off)  KW_FRESH_TIME (week)  MAX_RUN_COST (0.35)
"""

import json
import os
import re
import statistics
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

ACTOR = "memo23~xiaohongshu-all-in-one-scraper"
SUPABASE_URL = (os.environ.get("SUPABASE_URL") or "").strip().rstrip("/")

POLL_INTERVAL = 20
POLL_TIMEOUT = 900
PROTECTED = ("拍摄中", "已处理")
FREE_PLAN_NOTES = 20          # the actor's per-run cap on Apify's free plan
UID_RE = re.compile(r"\b([0-9a-f]{24})\b", re.I)


def _envf(name, default):
    try:
        return float(os.environ.get(name) or default)
    except ValueError:
        return float(default)


def _envi(name, default):
    try:
        return int(float(os.environ.get(name) or default))
    except ValueError:
        return int(default)


def _envs(name, default, allowed):
    v = (os.environ.get(name) or default).strip()
    return v if v in allowed else default


NOTES_PER_ACCOUNT = max(5, _envi("NOTES_PER_ACCOUNT", 15))
KW_RESULTS     = max(5, _envi("KW_RESULTS", 10))
KW_SORT        = _envs("KW_SORT", "mostLiked",
                       ("general", "latest", "mostLiked", "mostCommented", "mostSaved"))
KW_TIME        = _envs("KW_TIME", "halfYear", ("all", "day", "week", "halfYear"))
KW_KEEP        = _envi("KW_KEEP", 10)
# second search per keyword: the newest notes (this week), so every sync brings
# fresh notes and not only the same half-year hits. 0 turns it off.
KW_FRESH_RESULTS = min(FREE_PLAN_NOTES, max(0, _envi("KW_FRESH_RESULTS", 10)))
KW_FRESH_TIME  = _envs("KW_FRESH_TIME", "week", ("day", "week"))
# budget lock: if a sync could cost more than this (US$), the lowest-priority
# searches (this-week searches first, last keyword first) are skipped
MAX_RUN_COST   = _envf("MAX_RUN_COST", 0.35)
MIN_ER         = _envf("MIN_ER", 0.02)
MIN_COMMENTS   = _envi("MIN_COMMENTS", 10)
MIN_ENGAGE     = _envi("MIN_ENGAGE", 10)
OUTLIER_X      = _envf("OUTLIER_X", 1.5)
TOP_N_PER_COMP = _envi("TOP_N_PER_COMP", 3)
MAX_PER_COMP   = _envi("MAX_PER_COMP", 15)
DAYS_BACK      = _envi("DAYS_BACK", 120)
MAX_ROWS       = _envi("MAX_ROWS", 2500)
PARALLEL_RUNS  = max(1, _envi("PARALLEL_RUNS", 4))

# Apify prices for this actor (USD, from its store page) - only for the log line
PRICE_START, PRICE_NOTE, PRICE_PROFILE = 0.005, 0.003, 0.02


# ---------------------------------------------------------------------------
# HTTP helpers
# ---------------------------------------------------------------------------


def _request(url, method="GET", data=None, headers=None, timeout=60):
    hdrs = headers or {}
    body = None
    if data is not None:
        body = json.dumps(data).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=body, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            try:
                return json.loads(raw)
            except (json.JSONDecodeError, ValueError):
                return raw
    except urllib.error.HTTPError as exc:
        print(f"  HTTP {exc.code} for {method} {url.split('?')[0][:100]}")
        print(f"  Response: {exc.read().decode('utf-8', errors='replace')[:400]}")
        raise


def sb(path, method="GET", data=None, prefer=None):
    key = "".join(os.environ["SUPABASE_SERVICE_ROLE_KEY"].split())  # drop stray spaces/line breaks from pasting
    headers = {"apikey": key}  # new-style keys are not JWTs: apikey header only
    if prefer:
        headers["Prefer"] = prefer
    return _request(f"{SUPABASE_URL}/rest/v1/{path}", method, data, headers, 60)


# ---------------------------------------------------------------------------
# Sources (self-service list in Supabase)
# ---------------------------------------------------------------------------


def account_key(text):
    """'https://www.xiaohongshu.com/user/profile/<id>?xsec...' -> '<id>'.
    Share links (xhslink.com) and 小红书号 are passed through unchanged; the
    actor resolves them."""
    t = (text or "").strip().lstrip("@").strip()
    if "/user/profile/" in t:
        m = UID_RE.search(t.split("/user/profile/", 1)[1])
        if m:
            return m.group(1).lower()
    m = UID_RE.fullmatch(t)
    return m.group(1).lower() if m else t


def fetch_sources():
    rows = sb("competitors?select=username,tracker&active=is.true"
              "&tracker=in.(XHS,KW)")
    accounts, keywords = [], []
    for r in rows:
        v = (r.get("username") or "").strip()
        if not v:
            continue
        if r.get("tracker") == "KW":
            keywords.append(v)
        else:
            if "/explore/" in v or "/discovery/item/" in v:
                print(f"  WARNING: skipping a note link (needs a profile link): {v[:60]}")
                continue
            accounts.append(account_key(v))
    return list(dict.fromkeys(accounts)), list(dict.fromkeys(keywords))


# ---------------------------------------------------------------------------
# Apify: one run per source, a few at a time
# ---------------------------------------------------------------------------


def start_run(token, actor_input):
    res = _request(f"https://api.apify.com/v2/acts/{ACTOR}/runs?token={token}",
                   "POST", actor_input, timeout=120)
    return res["data"]["id"]


def wait_runs(token, runs):
    """runs: {run_id: label}. Returns {label: items or None}."""
    out, pending = {}, dict(runs)
    deadline = time.time() + POLL_TIMEOUT
    while pending and time.time() < deadline:
        time.sleep(POLL_INTERVAL)
        for rid, label in list(pending.items()):
            st = _request(f"https://api.apify.com/v2/actor-runs/{rid}?token={token}",
                          timeout=30)["data"]
            if st["status"] == "SUCCEEDED":
                items = _request(
                    f"https://api.apify.com/v2/datasets/{st['defaultDatasetId']}/items"
                    f"?token={token}&clean=true", timeout=120)
                out[label] = items if isinstance(items, list) else []
                del pending[rid]
            elif st["status"] in ("FAILED", "ABORTED", "TIMED-OUT"):
                print(f"  [{label}] run ended: {st['status']}")
                out[label] = None
                del pending[rid]
    for rid, label in pending.items():
        # abort so a run nobody will fetch stops billing
        try:
            _request(f"https://api.apify.com/v2/actor-runs/{rid}/abort?token={token}",
                     "POST", timeout=30)
            print(f"  [{label}] took over {POLL_TIMEOUT}s - aborted to stop billing")
        except Exception as exc:
            print(f"  [{label}] WARNING: could not abort {rid}: {exc}")
        out[label] = None
    return out


def scrape(token, jobs):
    """jobs: [(label, actor_input)] -> {label: items or None}"""
    results = {}
    for i in range(0, len(jobs), PARALLEL_RUNS):
        batch = jobs[i:i + PARALLEL_RUNS]
        runs = {}
        for label, inp in batch:
            try:
                runs[start_run(token, inp)] = label
                print(f"  started {label}")
            except urllib.error.HTTPError as exc:
                if exc.code == 401:
                    print("ERROR: Apify rejected APIFY_TOKEN. Copy the full token again from "
                          "console.apify.com/settings/integrations into the repo's Secrets.")
                    sys.exit(1)
                print(f"  [{label}] could not start: {exc}")
                results[label] = None
            except Exception as exc:
                print(f"  [{label}] could not start: {exc}")
                results[label] = None
        results.update(wait_runs(token, runs))
    # 小红书's data source sometimes fails for a minute: give each failed
    # search one more try (a failed run only costs its US$0.005 start fee)
    retry = [(label, inp) for label, inp in jobs
             if results.get(label) is None and not label.startswith("acc:")]
    if retry:
        print(f"  retrying {len(retry)} failed search(es) once: "
              + ", ".join(l for l, _ in retry))
        runs = {}
        for label, inp in retry:
            try:
                runs[start_run(token, inp)] = label
            except Exception as exc:
                print(f"  [{label}] retry could not start: {exc}")
        results.update(wait_runs(token, runs))
    return results


# ---------------------------------------------------------------------------
# Transform
# ---------------------------------------------------------------------------


def parse_date(v):
    if isinstance(v, (int, float)):
        v = v / 1000 if v > 1e11 else v
        return datetime.fromtimestamp(v, tz=timezone.utc).date().isoformat()
    if isinstance(v, str) and v:
        try:
            return datetime.fromisoformat(v.replace("Z", "+00:00")).date().isoformat()
        except ValueError:
            pass
    return None


def _int(v):
    try:
        return int(float(v or 0))
    except (TypeError, ValueError):
        return 0


def note_row(n, source, tracker, followers, today):
    nid = (n.get("noteId") or "").strip()
    if not nid:
        return None
    kind = (n.get("kind") or "").lower()
    video = kind == "video" or bool(n.get("videoUrl"))
    title = (n.get("title") or "").strip()
    text = (n.get("text") or "").strip()
    caption = title + ("\n" + text if text and text != title else "")
    cover = n.get("coverUrl")
    if not cover:
        imgs = n.get("images") or []
        if imgs:
            cover = imgs[0].get("url") if isinstance(imgs[0], dict) else imgs[0]
    tags = n.get("hashtags") or []
    likes, saves = _int(n.get("likes")), _int(n.get("saves"))
    comments, shares = _int(n.get("comments")), _int(n.get("shares"))
    author_id = (n.get("authorId") or "").strip().lower()
    return {
        "row": {
            "post_id": nid,
            "tracker": tracker,
            "source": source,
            "competitor": (n.get("authorName") or "").strip() or author_id or "?",
            "author_id": author_id or None,
            "caption": caption[:5000],
            "post_type": "视频" if video else "图文",
            "likes": likes,
            "saves": saves,
            "comments": comments,
            "shares": shares,
            "followers": followers,
            "post_date": parse_date(n.get("publishedAt")),
            "post_url": n.get("url") or f"https://www.xiaohongshu.com/explore/{nid}",
            "thumbnail_url": cover or None,
            "video_url": n.get("videoUrl") or None,
            "hashtags": ", ".join(tags) if isinstance(tags, list) else str(tags or ""),
            "is_video": video,
            "last_synced": today,
        },
        "eng": likes + saves + comments,
        "comments": comments,
    }


def pick_account(recs):
    """Judge an account's notes against the account itself."""
    engs = [r["eng"] for r in recs]
    med = statistics.median(engs) if len(engs) >= 3 else 0
    fol = recs[0]["row"]["followers"] if recs else 0
    keep_ids, kept = set(), []
    for r in recs:
        if r["eng"] < MIN_ENGAGE:
            continue
        er = r["eng"] / fol if fol else 0
        if er >= MIN_ER or r["comments"] >= MIN_COMMENTS or (med > 0 and r["eng"] >= OUTLIER_X * med):
            keep_ids.add(r["row"]["post_id"])
            kept.append(r)
    rescued = 0
    if len(kept) < TOP_N_PER_COMP:   # a quiet account still contributes its best notes
        for r in sorted(recs, key=lambda r: -r["eng"]):
            if r["row"]["post_id"] in keep_ids:
                continue
            keep_ids.add(r["row"]["post_id"])
            kept.append(r)
            rescued += 1
            if len(kept) >= TOP_N_PER_COMP:
                break
    if len(kept) > MAX_PER_COMP:
        kept = sorted(kept, key=lambda r: -r["eng"])[:MAX_PER_COMP]
    return kept, med, rescued


def suggest_accounts(kw_items, tracked):
    """Authors who show up in keyword results and are not tracked yet become
    un-ticked suggestions in `competitors` (refreshed every run)."""
    pat = urllib.parse.quote("系统推荐*")
    sb(f"competitors?tracker=eq.XHS&active=is.false&notes=like.{pat}",
       method="DELETE", prefer="return=minimal")
    existing = {account_key(r.get("username") or "")
                for r in sb("competitors?select=username")}
    stats = {}
    for n in kw_items:
        a = (n.get("authorId") or "").strip().lower()
        if not a or a in existing or a in tracked:
            continue
        s = stats.setdefault(a, {"name": n.get("authorName") or a, "hits": 0, "eng": 0})
        s["hits"] += 1
        s["eng"] += _int(n.get("likes")) + _int(n.get("saves")) + _int(n.get("comments"))
    top = sorted(stats.items(), key=lambda kv: (-kv[1]["hits"], -kv[1]["eng"]))[:8]
    if not top:
        print("[Suggest] no new accounts from keyword results this run")
        return
    today = datetime.now(timezone.utc).date().isoformat()
    sb("competitors", method="POST", prefer="return=minimal", data=[
        {"username": f"https://www.xiaohongshu.com/user/profile/{a}", "tracker": "XHS",
         "active": False,
         "notes": f"系统推荐 {today}:{s['name']}(关键词结果出现 {s['hits']} 次,"
                  f"互动 {s['eng']})— 觉得好就把 active 打勾"}
        for a, s in top])
    print("[Suggest] shortlist: " + ", ".join(s["name"] for _, s in top))


# ---------------------------------------------------------------------------
# Cleanup (dashboard weight, not Supabase limits - free tier holds 500MB)
# ---------------------------------------------------------------------------


def cleanup():
    rows = sb("posts?select=post_id,status,last_synced&order=last_synced.asc.nullsfirst")
    if len(rows) <= MAX_ROWS:
        print(f"[Cleanup] {len(rows)} rows <= {MAX_ROWS}, nothing removed")
        return
    overflow = len(rows) - MAX_ROWS
    victims = [r["post_id"] for r in rows if r.get("status") not in PROTECTED][:overflow]
    for i in range(0, len(victims), 100):
        chunk = ",".join(victims[i:i + 100])  # note IDs are hex: URL-safe
        sb(f"posts?post_id=in.({chunk})", method="DELETE", prefer="return=minimal")
    print(f"[Cleanup] removed {len(victims)} oldest unworked rows")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def build_rows(results, today):
    """Turn the Apify results into posts rows. Returns (rows, kw_items, tracked_ids)."""
    cutoff = (datetime.fromisoformat(today) - timedelta(days=DAYS_BACK)).date().isoformat()
    followers, names = {}, {}
    for items in results.values():
        for it in items or []:
            if it.get("type") == "creator":
                cid = (it.get("creatorId") or "").lower()
                followers[cid] = _int(it.get("followers"))
                names[cid] = it.get("name") or cid

    rows, kw_items = {}, []
    print(f"  {'来源':<30}{'抓到':>5}{'入选':>5}{'补位':>5}  基准")
    for label, items in results.items():
        if items is None:
            print(f"  {label:<30}  failed - skipped this time")
            continue
        notes = [n for n in items if n.get("type") == "note"]
        if label.startswith("acc:"):
            src = label[4:]
            cid = src if src in followers else next(
                ((it.get("creatorId") or "").lower() for it in items
                 if it.get("type") == "creator"), src)
            fol = followers.get(cid, 0)
            recs = [r for r in (note_row(n, src, "XHS", fol, today) for n in notes) if r]
            recs = [r for r in recs if not r["row"]["post_date"] or r["row"]["post_date"] >= cutoff]
            kept, med, rescued = pick_account(recs)
            for r in kept:
                rows[r["row"]["post_id"]] = r["row"]
            print(f"  @{names.get(cid, src)[:28]:<29}{len(notes):>5}{len(kept):>5}{rescued:>5}"
                  f"  中位互动 {int(med)} · {fol:,} 粉")
        else:
            fresh = label.startswith("kwnew:")
            kw = label.split(":", 1)[1]
            kw_items.extend(notes)
            recs = [r for r in (note_row(n, kw, "KW", followers.get(
                (n.get("authorId") or "").lower(), 0), today) for n in notes) if r]
            recs = [r for r in recs if r["eng"] >= MIN_ENGAGE]
            kept = sorted(recs, key=lambda r: -r["eng"])[:KW_KEEP]
            for r in kept:
                # an account's own row wins over the keyword copy of the same note
                rows.setdefault(r["row"]["post_id"], r["row"])
            how = f"mostLiked/{KW_FRESH_TIME}" if fresh else f"{KW_SORT}/{KW_TIME}"
            print(f"  🔍 {kw[:27]:<28}{len(notes):>5}{len(kept):>5}{0:>5}  {how}")
    return list(rows.values()), kw_items, set(followers)


def main():
    token = "".join((os.environ.get("APIFY_TOKEN") or "").split())
    if not token or not SUPABASE_URL or not os.environ.get("SUPABASE_SERVICE_ROLE_KEY"):
        print("ERROR: APIFY_TOKEN / SUPABASE_URL / SUPABASE_SERVICE_ROLE_KEY required")
        sys.exit(1)

    accounts, keywords = fetch_sources()
    if not accounts and not keywords:
        print("No active XHS accounts or KW keywords in Supabase - nothing to do.")
        return
    print(f"[XHS] {len(accounts)} accounts, {len(keywords)} keywords: " + ", ".join(keywords))
    if NOTES_PER_ACCOUNT > FREE_PLAN_NOTES or KW_RESULTS > FREE_PLAN_NOTES:
        print(f"  NOTE: Apify's free plan returns at most {FREE_PLAN_NOTES} notes per run "
              "for this actor; higher settings need a paid Apify plan.")
    # priority order: accounts, the half-year search per keyword, then the
    # this-week search per keyword. The budget lock trims from the end.
    jobs = [(f"acc:{a}", {"creators": [a], "includeCreatorNotes": True,
                          "maxNotesPerCreator": NOTES_PER_ACCOUNT,
                          "maxItems": NOTES_PER_ACCOUNT},
             PRICE_START + PRICE_PROFILE + NOTES_PER_ACCOUNT * PRICE_NOTE)
            for a in accounts]
    jobs += [(f"kw:{k}", {"keywords": [k], "maxResultsPerKeyword": KW_RESULTS,
                          "searchSort": KW_SORT, "searchTime": KW_TIME,
                          "maxItems": KW_RESULTS},
              PRICE_START + KW_RESULTS * PRICE_NOTE)
             for k in keywords]
    if KW_FRESH_RESULTS:
        jobs += [(f"kwnew:{k}", {"keywords": [k], "maxResultsPerKeyword": KW_FRESH_RESULTS,
                                 "searchSort": "mostLiked", "searchTime": KW_FRESH_TIME,
                                 "maxItems": KW_FRESH_RESULTS},
                  PRICE_START + KW_FRESH_RESULTS * PRICE_NOTE)
                 for k in keywords]
    est = sum(c for _, _, c in jobs)
    skipped = []
    while jobs and est > MAX_RUN_COST + 1e-9:
        label, _, cost = jobs.pop()
        est -= cost
        skipped.append(label)
    print(f"  most this run can cost on Apify: about US${est:.2f} "
          f"(budget lock US${MAX_RUN_COST:.2f})")
    if skipped:
        print(f"  BUDGET LOCK: skipped {len(skipped)} search(es) to stay under "
              f"US${MAX_RUN_COST:.2f}: " + ", ".join(reversed(skipped)))
    results = scrape(token, [(label, inp) for label, inp, _ in jobs])

    today = datetime.now(timezone.utc).date().isoformat()
    rows, kw_items, tracked = build_rows(results, today)
    print(f"  ── 合计 {len(rows)} 条入库")
    if rows:
        for i in range(0, len(rows), 100):
            sb("posts?on_conflict=post_id", method="POST", data=rows[i:i + 100],
               prefer="resolution=merge-duplicates,return=minimal")
        print(f"[Upsert] {len(rows)} rows written")
        # video links are signed and expire after a few days: this sync just
        # refreshed them, so give earlier failed transcriptions another try
        mark = urllib.parse.quote("(转录失败)")
        sb(f"posts?transcript=eq.{mark}&last_synced=eq.{today}",
           method="PATCH", data={"transcript": None}, prefer="return=minimal")
    else:
        print("[Upsert] nothing to write - check the table above")

    try:
        suggest_accounts(kw_items, tracked | set(accounts))
    except Exception as exc:
        print(f"[Suggest] skipped ({exc})")
    try:
        cleanup()
    except Exception as exc:
        print(f"[Cleanup] skipped ({exc})")

    if results and all(v is None for v in results.values()):
        print("ERROR: every Apify run failed - see the lines above")
        sys.exit(1)
    print("Done.")


if __name__ == "__main__":
    main()
