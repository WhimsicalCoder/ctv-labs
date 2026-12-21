"""Fetch and validate app-ads.txt, sellers.json and ads.cert records."""
import json
import re
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import urlparse

import requests
import tldextract

UA = "CTV-Supply-Scoreboard/1.0 (+https://github.com/)"
TIMEOUT = 20
MAX_TXT_BYTES = 5_000_000
MAX_SELLERS_BYTES = 400_000_000

_tld = tldextract.TLDExtract(suffix_list_urls=())  # bundled public suffix list, no network
DOMAIN_RE = re.compile(r"^(?=.{1,253}$)([a-z0-9-]{1,63}\.)+[a-z]{2,63}$")
VARIABLES = {"OWNERDOMAIN", "MANAGERDOMAIN", "CONTACT", "SUBDOMAIN", "INVENTORYPARTNERDOMAIN"}

# Ad systems whose sellers.json is not at https://<domain>/sellers.json
SELLERS_URL_OVERRIDES = {
    "google.com": "https://realtimebidding.google.com/sellers.json",
}


def root_domain(host_or_url: Optional[str]) -> Optional[str]:
    if not host_or_url:
        return None
    s = host_or_url.strip().lower()
    host = urlparse(s if "://" in s else "http://" + s).hostname or ""
    ext = _tld(host)
    if not ext.domain or not ext.suffix:
        return None
    return f"{ext.domain}.{ext.suffix}"


def host_of(host_or_url: Optional[str]) -> Optional[str]:
    if not host_or_url:
        return None
    s = host_or_url.strip().lower()
    return urlparse(s if "://" in s else "http://" + s).hostname


def _session() -> requests.Session:
    s = requests.Session()
    s.headers["User-Agent"] = UA
    return s


def _fetch(url: str, max_bytes: int, session: requests.Session) -> Dict[str, Any]:
    out: Dict[str, Any] = {"url": url, "status": None, "final_url": None, "content_type": None,
                           "redirects": [], "body": None, "error": None}
    try:
        with session.get(url, timeout=TIMEOUT, stream=True, allow_redirects=True) as r:
            out["status"] = r.status_code
            out["final_url"] = r.url
            out["content_type"] = (r.headers.get("Content-Type") or "").lower()
            out["redirects"] = [h.headers.get("Location") for h in r.history]
            if r.status_code == 200:
                buf = bytearray()
                for chunk in r.iter_content(65536):
                    buf += chunk
                    if len(buf) > max_bytes:
                        out["error"] = "file too large"
                        break
                out["body"] = bytes(buf)
    except requests.RequestException as e:
        out["error"] = type(e).__name__
    return out


# ---------------------------------------------------------------- app-ads.txt
def parse_ads_txt(text: str) -> Dict[str, Any]:
    records, variables, errors = [], {}, []
    seen, dupes = set(), 0
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        if "=" in line and "," not in line.split("=", 1)[0]:
            k, v = line.split("=", 1)
            k = k.strip().upper()
            if k in VARIABLES:
                variables.setdefault(k, []).append(v.strip())
            else:
                errors.append({"line": n, "text": raw[:120], "why": f"unknown variable {k}"})
            continue
        f = [x.strip() for x in line.split(",")]
        if len(f) < 3:
            errors.append({"line": n, "text": raw[:120], "why": "fewer than 3 fields"})
            continue
        dom, acct, rel = f[0].lower(), f[1], f[2].upper()
        why = None
        if not DOMAIN_RE.match(dom):
            why = "ad system domain is not a valid domain"
        elif not acct or " " in acct:
            why = "missing or malformed seller account ID"
        elif rel not in ("DIRECT", "RESELLER"):
            why = "relationship must be DIRECT or RESELLER"
        if why:
            errors.append({"line": n, "text": raw[:120], "why": why})
            continue
        key = (dom, acct.lower(), rel)
        if key in seen:
            dupes += 1
            continue
        seen.add(key)
        records.append({"domain": dom, "seller_id": acct, "rel": rel,
                        "caid": f[3] if len(f) > 3 and f[3] else None})
    return {"records": records, "variables": variables, "errors": errors, "duplicates": dupes}


def fetch_app_ads(host: str, session: Optional[requests.Session] = None,
                  scheme: str = "https") -> Dict[str, Any]:
    """Fetch app-ads.txt per IAB spec: try the host, then its root domain."""
    session = session or _session()
    hosts = [host]
    root = root_domain(host)
    if root and root != host:
        hosts.append(root)
    attempts = []
    for h in hosts:
        res = _fetch(f"{scheme}://{h}/app-ads.txt", MAX_TXT_BYTES, session)
        attempts.append({k: res[k] for k in ("url", "status", "error")})
        body = res["body"]
        if res["status"] == 200 and body is not None:
            text = body.decode("utf-8", "replace").lstrip("\ufeff")
            if text.lstrip()[:1] == "<" or "<html" in text[:500].lower():
                attempts[-1]["error"] = "HTML page instead of text (soft 404)"
                continue
            final_root = root_domain(res["final_url"])
            return {"found": True, "url": res["url"], "final_url": res["final_url"],
                    "content_type": res["content_type"],
                    "is_text_plain": res["content_type"].startswith("text/plain"),
                    "https": (res["final_url"] or "").startswith("https://"),
                    "offsite_redirect": bool(res["redirects"]) and final_root != root_domain(h),
                    "attempts": attempts, **parse_ads_txt(text)}
    return {"found": False, "attempts": attempts}


# ---------------------------------------------------------------- sellers.json
def sellers_url(ad_domain: str) -> str:
    return SELLERS_URL_OVERRIDES.get(ad_domain, f"https://{ad_domain}/sellers.json")


def fetch_sellers(ad_domain: str, session: Optional[requests.Session] = None,
                  url: Optional[str] = None) -> Dict[str, Any]:
    session = session or _session()
    res = _fetch(url or sellers_url(ad_domain), MAX_SELLERS_BYTES, session)
    out: Dict[str, Any] = {"domain": ad_domain, "url": res["url"], "status": res["status"],
                           "ok": False, "error": res["error"], "index": {}}
    if res["status"] != 200 or res["body"] is None or res["error"]:
        out["error"] = out["error"] or f"HTTP {res['status']}"
        return out
    try:
        doc = json.loads(res["body"])
    except ValueError:
        out["error"] = "invalid JSON"
        return out
    sellers = doc.get("sellers") if isinstance(doc, dict) else None
    if not isinstance(sellers, list):
        out["error"] = "no sellers array"
        return out
    idx: Dict[str, Dict[str, Any]] = {}
    dup = conf = pub_total = pub_with_domain = 0
    types = {"PUBLISHER": 0, "INTERMEDIARY": 0, "BOTH": 0, "OTHER": 0}
    for s in sellers:
        if not isinstance(s, dict):
            continue
        sid = str(s.get("seller_id", "")).strip()
        st = str(s.get("seller_type", "")).upper()
        types[st if st in types else "OTHER"] += 1
        c = bool(s.get("is_confidential"))
        conf += c
        if st in ("PUBLISHER", "BOTH") and not c:
            pub_total += 1
            pub_with_domain += bool(s.get("domain"))
        if sid in idx:
            dup += 1
        idx[sid] = {"t": st, "d": (s.get("domain") or "").lower() or None, "c": c,
                    "p": bool(s.get("is_passthrough"))}
    n = max(len(idx), 1)
    out.update({
        "ok": True, "error": None, "index": idx, "seller_count": len(idx),
        "has_contact_email": bool(doc.get("contact_email")),
        "has_version": bool(doc.get("version")),
        "has_identifiers": bool(doc.get("identifiers")),
        "duplicate_ids": dup, "types": types,
        "confidential_ratio": round(conf / n, 4),
        "publisher_domain_ratio": round(pub_with_domain / pub_total, 4) if pub_total else 1.0,
    })
    return out


def verify_record(rec: Dict[str, Any], sellers: Optional[Dict[str, Any]],
                  app_roots: set) -> str:
    """Return a status for one app-ads.txt line against the SSP's sellers.json."""
    if sellers is None:
        return "unchecked"
    if not sellers.get("ok"):
        return "no_sellers_json"
    idx = sellers["index"]
    s = idx.get(rec["seller_id"]) or idx.get(rec["seller_id"].lower())
    if s is None:
        s = next((v for k, v in idx.items() if k.lower() == rec["seller_id"].lower()), None)
    if s is None:
        return "seller_id_not_found"
    if rec["rel"] == "DIRECT" and s["t"] == "INTERMEDIARY":
        return "type_mismatch"
    if rec["rel"] == "RESELLER" and s["t"] == "PUBLISHER":
        return "type_mismatch"
    if s["c"]:
        return "confidential"
    if rec["rel"] == "DIRECT":
        return "verified_domain_match" if root_domain(s["d"]) in app_roots else "verified_domain_mismatch"
    return "verified"


# ---------------------------------------------------------------- ads.cert
def _doh_txt(name: str) -> List[str]:
    """TXT lookup: dnspython if available, else DNS-over-HTTPS."""
    try:
        import dns.resolver  # type: ignore
        try:
            ans = dns.resolver.resolve(name, "TXT", lifetime=8)
            return ["".join(p.decode() for p in r.strings) for r in ans]
        except Exception:
            return []
    except ImportError:
        pass
    try:
        r = requests.get("https://dns.google/resolve", params={"name": name, "type": "TXT"}, timeout=8)
        return [a["data"].strip('"') for a in r.json().get("Answer", []) if a.get("type") == 16]
    except Exception:
        return []


def check_adscert(domain: Optional[str], txt: Callable[[str], List[str]] = _doh_txt) -> Dict[str, Any]:
    """ads.cert Authenticated Connections: key record at _adscert.<domain>,
    optional delivery policy at _delivery._adscert.<domain> (v=adpf a=<signing domain>)."""
    out = {"domain": domain, "key_record": False, "policy_record": False,
           "delegated_to": None, "valid": False, "records": []}
    if not domain:
        return out

    def has_key(d: str) -> bool:
        recs = txt(f"_adscert.{d}")
        out["records"] += recs
        return any("v=adcrtd" in r and "k=x25519" in r and "p=" in r for r in recs)

    out["key_record"] = has_key(domain)
    pol = txt(f"_delivery._adscert.{domain}")
    out["records"] += pol
    for p in pol:
        if "v=adpf" in p:
            out["policy_record"] = True
            m = re.search(r"\ba=([a-z0-9.-]+)", p)
            if m and m.group(1) != domain:
                out["delegated_to"] = m.group(1)
    if out["key_record"]:
        out["valid"] = True
    elif out["delegated_to"]:
        out["valid"] = has_key(out["delegated_to"])
    return out
