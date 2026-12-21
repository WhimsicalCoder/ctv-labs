"""Offline end-to-end test: fixtures stand in for publisher/SSP servers and DNS."""
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parents[1] / "crawler"))
import checks, crawl

APPADS_GOOD = """# good app
OWNERDOMAIN=goodtv.example.com
sspone.com, 1001, DIRECT, abc123
sspone.com, 2002, RESELLER, abc123
ssptwo.com, pub-9, DIRECT, f08c47fec0942fa0
ssptwo.com, pub-9, DIRECT, f08c47fec0942fa0
"""
APPADS_BAD = """sspone.com, 9999, DIRECT
ssptwo.com, 55, RESELLER
this line is broken
ssptwo.com 77 DIRECT
"""
SELLERS1 = {"version": "1.0", "contact_email": "a@sspone.com", "identifiers": [{"name": "x", "value": "y"}],
            "sellers": [{"seller_id": "1001", "seller_type": "PUBLISHER", "domain": "goodtv.example.com"},
                        {"seller_id": "2002", "seller_type": "INTERMEDIARY", "domain": "reseller.example.com"}]}
SELLERS2 = {"sellers": [{"seller_id": "pub-9", "seller_type": "BOTH", "domain": "goodtv.example.com"},
                        {"seller_id": "55", "seller_type": "PUBLISHER", "is_confidential": 1}]}
ROUTES = {
  "https://goodtv.example.com/app-ads.txt": (200, "text/plain", APPADS_GOOD),
  "https://badtv.example.com/app-ads.txt": (200, "text/html", "<html>not found</html>"),
  "https://example.com/app-ads.txt": (200, "text/plain; charset=utf-8", APPADS_BAD),
  "https://sspone.com/sellers.json": (200, "application/json", json.dumps(SELLERS1)),
  "https://ssptwo.com/sellers.json": (200, "application/json", json.dumps(SELLERS2)),
}
DNS = {"_adscert.example.com": ["v=adcrtd k=x25519 h=sha256 p=abc"],
       "_delivery._adscert.sspone.com": ["v=adpf a=sspone.com"],
       "_adscert.sspone.com": ["v=adcrtd k=x25519 h=sha256 p=zzz"]}

def fake_fetch(url, max_bytes, session):
    st, ct, body = ROUTES.get(url, (404, "text/html", ""))
    return {"url": url, "status": st, "final_url": url, "content_type": ct, "redirects": [],
            "body": body.encode() if st == 200 else None, "error": None}

def test_pipeline():
    checks._fetch = fake_fetch
    apps = [{"bundle": "111", "name": "Good TV", "store": "roku", "developer_url": "https://goodtv.example.com"},
            {"bundle": "B0BAD", "name": "Bad TV", "store": "amazon-fire", "developer_url": "badtv.example.com"},
            {"bundle": "g000", "name": "No Domain", "store": "samsung"}]
    out_apps, out_sellers = crawl.run(apps, txt=lambda n: DNS.get(n, []), workers=2)
    by = {a["bundle"]: a for a in out_apps}
    for a in out_apps:
        print(a["name"], a["grade"], a["score"], a["checks"], a["issues"])
    for s in out_sellers:
        print(s["domain"], s["grade"], s["score"], s["checks"], s["issues"])
    g, b, n = by["111"], by["B0BAD"], by["g000"]
    assert g["stats"]["verified_ratio"] == 1 and g["stats"]["domain_match_ratio"] == 1
    assert g["grade"] == "A+" and g["adscert"]["valid"]   # example.com root has an ads.cert key
    import score
    capped = score.score_app(checks.fetch_app_ads("goodtv.example.com"), ["verified_domain_match"] * 3, {"valid": False})
    assert capped["grade"] == "A", capped   # same file without ads.cert cannot reach A+
    assert b["ads_url"] == "https://example.com/app-ads.txt"   # fell back to root domain after soft 404
    assert b["adscert"]["valid"]
    assert {x["status"] for x in b["bad_lines"]} == {"seller_id_not_found", "type_mismatch"}
    assert b["grade"] == "F" or b["grade"] in "CD"
    assert n["grade"] == "F"
    s1 = next(s for s in out_sellers if s["domain"] == "sspone.com")
    assert s1["adscert"]["valid"] and s1["grade"] == "A+"
    print("OK")

if __name__ == "__main__":
    test_pipeline()
