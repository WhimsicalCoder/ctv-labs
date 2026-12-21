#!/usr/bin/env python3
"""CTV Supply Scoreboard crawler.

1. Builds the CTV app list from OpenSincera (seed file and/or discovery).
2. Fetches each app's app-ads.txt from its developer domain.
3. Fetches sellers.json for every ad system those files reference.
4. Checks ads.cert DNS records for apps and ad systems.
5. Scores and grades everything, writes docs/data.json for the site.

Usage:
  OPENSINCERA_API_KEY=... python crawler/crawl.py --seeds crawler/seeds.csv --discover --max-apps 500
"""
import argparse
import csv
import json
import sys
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import checks  # noqa: E402
import score  # noqa: E402
from sincera import Sincera  # noqa: E402


def log(msg):
    print(f"[{datetime.now():%H:%M:%S}] {msg}", flush=True)


def read_seeds(path):
    if not path or not Path(path).exists():
        return []
    with open(path, newline="", encoding="utf-8-sig") as f:
        rows = list(csv.reader(f))
    if not rows:
        return []
    head = [h.strip().lower() for h in rows[0]]
    col = next((i for i, h in enumerate(head) if h in ("bundle", "bundle_id", "app_bundle", "app_id")), None)
    body = rows[1:] if col is not None else rows
    col = col or 0
    return [r[col].strip() for r in body if len(r) > col and r[col].strip()]


def build_app_list(sc, seeds, discover, max_apps, cache_path):
    cache = json.loads(Path(cache_path).read_text()) if cache_path and Path(cache_path).exists() else {}
    bundles, mappings = [], {}
    for b in seeds:
        if b.lower() not in {x.lower() for x in bundles}:
            bundles.append(b)
    if discover and len(bundles) < max_apps:
        for m in sc.iter_ctv_mappings():
            b = str(m.get("bundle_id", "")).strip()
            if b and b not in mappings and b not in bundles:
                bundles.append(b); mappings[b] = m
            if len(bundles) >= max_apps:
                break
    bundles = bundles[:max_apps]
    apps = []
    for i, b in enumerate(bundles, 1):
        if b in cache and time.time() - cache[b].get("_ts", 0) < 7 * 86400:
            apps.append(cache[b]); continue
        try:
            a = sc.resolve_app(b, mappings.get(b))
        except RuntimeError as e:
            log(f"Stopping OpenSincera lookups: {e}"); break
        a["_ts"] = time.time()
        cache[b] = a; apps.append(a)
        if i % 25 == 0:
            log(f"OpenSincera: {i}/{len(bundles)} apps resolved")
    if cache_path:
        Path(cache_path).write_text(json.dumps(cache))
    return apps


def run(apps, max_ssps=200, workers=16, txt=checks._doh_txt):
    # app-ads.txt
    def do_app(a):
        host = checks.host_of(a.get("developer_url")) or checks.host_of(a.get("publisher_domain"))
        a["ads_host"] = host
        a["ads"] = checks.fetch_app_ads(host) if host else {"found": False, "attempts": [],
                                                            "why": "no developer domain on file"}
        a["adscert"] = checks.check_adscert(checks.root_domain(host), txt)
        return a
    log(f"Crawling app-ads.txt for {len(apps)} apps")
    with ThreadPoolExecutor(workers) as ex:
        apps = list(ex.map(do_app, apps))

    # sellers.json for the most-referenced ad systems
    refs = Counter(r["domain"] for a in apps if a["ads"].get("found") for r in a["ads"]["records"])
    ssp_domains = [d for d, _ in refs.most_common(max_ssps)]
    log(f"Fetching sellers.json for {len(ssp_domains)} ad systems")
    with ThreadPoolExecutor(max(4, workers // 2)) as ex:
        sellers = dict(zip(ssp_domains, ex.map(checks.fetch_sellers, ssp_domains)))
    with ThreadPoolExecutor(workers) as ex:
        ssp_cert = dict(zip(ssp_domains, ex.map(lambda d: checks.check_adscert(d, txt), ssp_domains)))

    # verify + score apps
    ssp_hits = defaultdict(lambda: [0, 0])
    out_apps = []
    for a in apps:
        ads = a["ads"]
        roots = {checks.root_domain(a["ads_host"])} if a.get("ads_host") else set()
        roots |= {checks.root_domain(v) for v in ads.get("variables", {}).get("OWNERDOMAIN", [])}
        roots |= {checks.root_domain(a.get(k)) for k in ("publisher_domain", "owner_domain") if a.get(k)}
        statuses, bad_lines = [], []
        for r in ads.get("records", []):
            st = checks.verify_record(r, sellers.get(r["domain"]), roots)
            statuses.append(st)
            if r["domain"] in sellers and sellers[r["domain"]].get("ok"):
                ssp_hits[r["domain"]][1] += 1
                ssp_hits[r["domain"]][0] += st.startswith("verified") or st == "confidential"
            if st in ("seller_id_not_found", "type_mismatch", "no_sellers_json", "verified_domain_mismatch"):
                bad_lines.append({"domain": r["domain"], "seller_id": r["seller_id"], "rel": r["rel"], "status": st})
        sc = score.score_app(ads, statuses, a["adscert"])
        out_apps.append({
            "bundle": a["bundle"], "name": a.get("name"), "store": a.get("store"),
            "developer": a.get("developer"), "publisher": a.get("publisher_name"),
            "store_url": a.get("store_url"), "ads_host": a.get("ads_host"),
            "ads_url": ads.get("final_url") or ads.get("url"),
            "a2cr": a.get("a2cr"), "supply_paths": a.get("total_supply_paths"),
            "resellers": a.get("reseller_count"),
            "adscert": {k: a["adscert"][k] for k in ("valid", "key_record", "policy_record", "delegated_to")},
            "parse_errors": ads.get("errors", [])[:25], "bad_lines": bad_lines[:50],
            "attempts": ads.get("attempts", []),
            **sc,
        })

    out_sellers = []
    for d in ssp_domains:
        sj, hits = sellers[d], ssp_hits[d]
        sc = score.score_seller(sj, ssp_cert[d], hits[0] / hits[1] if hits[1] else 0)
        out_sellers.append({
            "domain": d, "sellers_url": sj["url"], "apps_referencing": refs[d],
            "seller_count": sj.get("seller_count"), "types": sj.get("types"),
            "confidential_ratio": sj.get("confidential_ratio"),
            "publisher_domain_ratio": sj.get("publisher_domain_ratio"),
            "line_match_ratio": round(hits[0] / hits[1], 3) if hits[1] else None,
            "adscert": {k: ssp_cert[d][k] for k in ("valid", "key_record", "policy_record", "delegated_to")},
            **sc,
        })
    return out_apps, out_sellers


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", default="crawler/seeds.csv")
    ap.add_argument("--discover", action="store_true", help="also page OpenSincera bundle mappings for CTV apps")
    ap.add_argument("--max-apps", type=int, default=2000)
    ap.add_argument("--max-ssps", type=int, default=200)
    ap.add_argument("--cache", default="crawler/.sincera_cache.json")
    ap.add_argument("--out", default="docs/data.json")
    args = ap.parse_args()

    sc = Sincera()
    apps = build_app_list(sc, read_seeds(args.seeds), args.discover, args.max_apps, args.cache)
    log(f"{len(apps)} CTV apps ({sc.calls} OpenSincera calls)")
    out_apps, out_sellers = run(apps, args.max_ssps)
    out_apps.sort(key=lambda x: -x["score"]); out_sellers.sort(key=lambda x: -x["score"])
    data = {"generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "demo": False, "source": "OpenSincera app list; live crawl of app-ads.txt, sellers.json, ads.cert DNS",
            "apps": out_apps, "sellers": out_sellers}
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(data, separators=(",", ":")))
    g = Counter(a["grade"] for a in out_apps)
    log(f"Wrote {args.out}: {len(out_apps)} apps, {len(out_sellers)} sellers. Grades: {dict(g)}")


if __name__ == "__main__":
    main()
