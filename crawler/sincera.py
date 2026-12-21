"""OpenSincera 1.1 client: CTV app discovery and app/publisher lookups."""
import os
import re
import time
from typing import Any, Dict, Iterator, List, Optional

import requests

BASE_URL = "https://open.sincera.io/api"
DELAY_SEC = 0.67  # ~90 req/min; OpenSincera limit is 100/min, 30,000/day

# OpenSincera app_type / store slugs that count as CTV
CTV_SLUGS = {"roku", "amazon-fire", "samsung", "lg", "vizio", "set-top", "playstation"}
APP_TYPE_TO_SLUG = {
    "roku": "roku", "amazon": "amazon-fire", "fire": "amazon-fire",
    "samsung": "samsung", "tizen": "samsung", "lg": "lg", "webos": "lg",
    "vizio": "vizio", "smartcast": "vizio",
    "set-top": "set-top", "comcast": "set-top", "cox": "set-top", "playstation": "playstation",
    "apple": "apple-ios", "ios": "apple-ios", "tvos": "apple-ios",
    "google": "google-play", "android": "google-play", "microsoft": "microsoft",
}
# Store-listing fields that may hold the developer website (app-ads.txt host)
DEV_URL_KEYS = ("developer_url", "developer_website", "website", "developer_domain",
                "seller_url", "support_url", "privacy_policy_url")


def slug_for(app_type: Optional[str]) -> Optional[str]:
    if not app_type:
        return None
    t = app_type.lower()
    for key, slug in APP_TYPE_TO_SLUG.items():
        if key in t:
            return slug
    return None


def infer_slugs(bundle: str) -> List[str]:
    b = bundle.lower()
    if re.fullmatch(r"\d+", b):
        return ["roku", "apple-ios"]
    if re.fullmatch(r"id\d+", b):
        return ["apple-ios"]
    if re.fullmatch(r"b0[0-9a-z]{8}", b):
        return ["amazon-fire"]
    if re.fullmatch(r"g\d{8,}", b):
        return ["samsung"]
    if "." in b:
        return ["google-play", "amazon-fire"]
    return ["lg", "vizio", "samsung"]


class Sincera:
    def __init__(self, api_key: Optional[str] = None, base_url: str = BASE_URL, delay: float = DELAY_SEC):
        self.key = (api_key or os.environ.get("OPENSINCERA_API_KEY", "")).strip()
        if not self.key:
            raise RuntimeError("Set OPENSINCERA_API_KEY")
        self.base = base_url.rstrip("/")
        self.delay = delay
        self._last = 0.0
        self.s = requests.Session()
        self.s.headers.update({"Authorization": f"Bearer {self.key}",
                               "User-Agent": "CTV-Supply-Scoreboard/1.0"})
        self.calls = 0
        self._pubs: Dict[Any, Optional[Dict[str, Any]]] = {}

    def get(self, path: str, params: Dict[str, Any]) -> Optional[Any]:
        for attempt in range(4):
            wait = self.delay - (time.time() - self._last)
            if wait > 0:
                time.sleep(wait)
            self._last = time.time()
            self.calls += 1
            try:
                r = self.s.get(f"{self.base}{path}", params=params, timeout=25)
            except requests.RequestException:
                time.sleep(2)
                continue
            if r.status_code == 429:
                time.sleep(2 ** (attempt + 2))
                continue
            if r.status_code == 401:
                raise RuntimeError("OpenSincera rejected the API key (HTTP 401)")
            if r.status_code != 200:
                return None
            try:
                data = r.json()
            except ValueError:
                return None
            if isinstance(data, dict) and data.get("error"):
                return None
            return data
        return None

    # ---- discovery -------------------------------------------------------
    def iter_ctv_mappings(self, max_pages: int = 500) -> Iterator[Dict[str, Any]]:
        """Page through /bundle_mapping and yield CTV-store mappings.

        Calling /bundle_mapping without a bundle filter returns pages of all
        mappings. Stops when a page is empty or repeats the previous one.
        """
        seen_first, total = None, max_pages
        page = 0
        while page < min(total, max_pages):
            page += 1
            data = self.get("/bundle_mapping", {"page": page})
            if isinstance(data, dict) and data.get("pagination", {}).get("total_pages"):
                total = int(data["pagination"]["total_pages"])
            items = data if isinstance(data, list) else (data or {}).get("bundle_mappings", [])
            if not items:
                return
            first = str(items[0].get("bundle_id"))
            if first == seen_first:
                return  # API ignored the page param
            seen_first = first
            for it in items:
                if slug_for(it.get("app_type")) in CTV_SLUGS:
                    yield it

    # ---- lookups ---------------------------------------------------------
    def mapping(self, bundle: str) -> Optional[Dict[str, Any]]:
        data = self.get("/bundle_mapping", {"bundle": bundle})  # never ?bundle_id=
        items = data if isinstance(data, list) else (data or {}).get("bundle_mappings", [])
        for it in items or []:
            if str(it.get("bundle_id", "")).lower() == bundle.lower():
                return it
        return None

    def app_meta(self, slug: str, bundle: str) -> Optional[Dict[str, Any]]:
        b = re.sub(r"^id(?=\d+$)", "", bundle, flags=re.I) if slug == "apple-ios" else bundle
        d = self.get(f"/appstores/{slug}", {"bundle": b})
        return d if isinstance(d, dict) else None

    def publisher(self, pid: Any = None, domain: Optional[str] = None) -> Optional[Dict[str, Any]]:
        key = pid if pid is not None else domain
        if key not in self._pubs:  # many CTV apps share one publisher
            d = self.get("/publishers", {"id": pid} if pid is not None else {"domain": domain})
            self._pubs[key] = d if isinstance(d, dict) else None
        return self._pubs[key]

    def resolve_app(self, bundle: str, mapping: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        mapping = mapping or self.mapping(bundle)
        pid = (mapping or {}).get("publisher_id")
        slug = slug_for((mapping or {}).get("app_type"))
        meta, used = None, None
        # set-top and console bundles have no store endpoint; skip the wasted call
        cands = [] if slug in ("set-top", "playstation") else ([slug] if slug else infer_slugs(bundle))
        for cand in cands:
            meta = self.app_meta(cand, bundle)
            if meta:
                used = cand
                break
        pid = pid or (meta or {}).get("publisher_id")
        pub = self.publisher(pid=int(pid)) if pid else None
        dev_url = next((meta[k] for k in DEV_URL_KEYS if meta and meta.get(k)), None)
        return {
            "bundle": bundle,
            "store": used or slug,
            "name": (meta or {}).get("name") or (pub or {}).get("name") or bundle,
            "developer": (meta or {}).get("developer_name"),
            "store_url": (meta or {}).get("store_url"),
            "developer_url": dev_url,
            "publisher_id": pid,
            "publisher_name": (pub or {}).get("name"),
            "publisher_domain": (pub or {}).get("domain"),
            "owner_domain": (pub or {}).get("owner_domain"),
            "supply_type": (pub or {}).get("primary_supply_type"),
            "a2cr": (pub or {}).get("avg_ads_to_content_ratio"),
            "total_supply_paths": (pub or {}).get("total_supply_paths"),
            "reseller_count": (pub or {}).get("reseller_count"),
        }
