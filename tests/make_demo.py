"""Build docs/data.json from fictional apps and SSPs, run through the real scoring code."""
import json, random, sys
from datetime import datetime, timezone
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parents[1] / "crawler"))
import checks, crawl

random.seed(7)
SSPS = ["streamhub.example", "brightex.example", "tidalads.example", "northpipe.example", "castmarket.example",
        "loopx.example", "verdantssp.example", "orbitbid.example", "helixmedia.example", "quayexchange.example",
        "pillarads.example", "nimbusx.example", "fernmarket.example", "kitepath.example"]
WORDS = ["River", "Summit", "Lantern", "Harbor", "Prairie", "Comet", "Maple", "Atlas", "Cedar", "Beacon", "Pixel",
         "Echo", "Granite", "Juniper", "Velvet", "Nova", "Willow", "Tundra", "Coral", "Falcon"]
KINDS = ["TV", "Classics", "News Now", "Kids", "Sports Live", "Movies", "Cooking", "Westerns", "Docs", "Anime"]
STORES = ["roku", "amazon-fire", "samsung", "lg", "vizio"]
ROUTES, DNS, sellers_docs = {}, {}, {s: [] for s in SSPS}
ssp_quality = {s: random.random() for s in SSPS}
for s in SSPS:
    q = ssp_quality[s]
    if q > 0.45: DNS[f"_adscert.{s}"] = ["v=adcrtd k=x25519 h=sha256 p=demo"]

apps = []
for i in range(80):
    name = f"{random.choice(WORDS)} {random.choice(KINDS)}"
    host = f"{name.lower().replace(' ', '')}{i}.example"
    store = random.choice(STORES)
    bundle = {"roku": str(500000 + i * 37), "amazon-fire": f"b0demo{i:04d}", "samsung": f"g{30000000000 + i}",
              "lg": f"demo_{i}", "vizio": f"demo.vizio.{i}"}[store]
    q = random.random()
    apps.append({"bundle": bundle, "name": name, "store": store, "developer": f"{name} Media",
                 "developer_url": f"https://{host}", "a2cr": round(random.uniform(8, 30), 1),
                 "total_supply_paths": random.randint(20, 900), "reseller_count": random.randint(5, 200)})
    if q < 0.1:
        continue  # no app-ads.txt
    lines = [f"OWNERDOMAIN={host}"] if q > 0.35 else []
    used = random.sample(SSPS, random.randint(3, 10))
    for j, s in enumerate(used):
        sid = f"{i}-{j}"
        rel = "DIRECT" if (j < 2 or random.random() < q * 0.6) else "RESELLER"
        caid = f",{s[:6]}caid" if random.random() < q else ""
        lines.append(f"{s}, {sid}, {rel}{caid}")
        r = random.random()
        if r < 0.15 * (1.3 - q):
            continue  # seller id missing from sellers.json
        st = "PUBLISHER" if rel == "DIRECT" else "INTERMEDIARY"
        if r < 0.22 * (1.3 - q): st = "INTERMEDIARY" if rel == "DIRECT" else "PUBLISHER"
        dom = host if rel == "DIRECT" and random.random() < 0.6 + q * 0.4 else f"other{j}.example"
        sellers_docs[s].append({"seller_id": sid, "seller_type": st, "domain": dom,
                                "is_confidential": int(random.random() > ssp_quality[s] + 0.6)})
    if q < 0.2: lines.append("broken line without commas")
    if q < 0.3 and lines: lines.append(lines[-1])
    ct = "text/plain" if q > 0.15 else "text/html"
    ROUTES[f"https://{host}/app-ads.txt"] = (200, ct, "\n".join(lines) + "\n")
    if q > 0.85: DNS[f"_adscert.{host}"] = ["v=adcrtd k=x25519 h=sha256 p=demo"]
for s, docs in sellers_docs.items():
    q = ssp_quality[s]
    if q < 0.08: continue  # SSP with no sellers.json
    for k in range(int(40 * (1 - q))):
        docs.append({"seller_id": f"x{k}", "seller_type": "PUBLISHER", "is_confidential": 1})
    doc = {"sellers": docs}
    if q > 0.3: doc["contact_email"] = f"ops@{s}"
    if q > 0.5: doc["version"] = "1.0"
    if q > 0.7: doc["identifiers"] = [{"name": "TAG-ID", "value": "demo"}]
    ROUTES[f"https://{s}/sellers.json"] = (200, "application/json", json.dumps(doc))

def fake_fetch(url, max_bytes, session):
    st, ct, body = ROUTES.get(url, (404, "text/html", ""))
    return {"url": url, "status": st, "final_url": url, "content_type": ct, "redirects": [],
            "body": body.encode() if st == 200 else None, "error": None}
checks._fetch = fake_fetch
out_apps, out_sellers = crawl.run(apps, txt=lambda n: DNS.get(n, []), workers=4)
out_apps.sort(key=lambda x: -x["score"]); out_sellers.sort(key=lambda x: -x["score"])
data = {"generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "demo": True,
        "source": "Demo data: fictional apps and SSPs, scored by the real crawler rules",
        "apps": out_apps, "sellers": out_sellers}
Path("docs/data.json").write_text(json.dumps(data, separators=(",", ":")))
from collections import Counter
print(Counter(a["grade"] for a in out_apps), Counter(s["grade"] for s in out_sellers))
