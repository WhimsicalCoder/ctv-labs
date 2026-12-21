# CTV Supply Scoreboard

Public scoreboard that grades CTV apps and SSPs (A+ to F) on app-ads.txt, sellers.json and ads.cert, in the style of SSL Labs.

- `crawler/` builds the CTV app list from OpenSincera, crawls app-ads.txt, sellers.json and ads.cert DNS, scores everything and writes `docs/data.json`.
- `docs/` is the static site (one `index.html` that reads `data.json`). GitHub Pages serves it.
- `.github/workflows/crawl.yml` runs the crawl every Monday and commits fresh data.

## Set up (about 10 minutes)

1. Create a public GitHub repo and push this folder to it.
2. Repo **Settings > Secrets and variables > Actions**: add `OPENSINCERA_API_KEY`.
3. Repo **Settings > Pages**: deploy from branch `main`, folder `/docs`.
4. **Actions > Crawl and publish scoreboard > Run workflow** for the first crawl. The site updates when it finishes.

The API key only lives in the Actions secret. It is never written to the site.

## App list

- `crawler/seeds.csv`: one `bundle` column. Put your own CTV bundle list here (it is always crawled first).
- `--discover` pages OpenSincera `/bundle_mapping` (54 pages as of Dec 2026) and keeps Roku, Fire TV, Samsung, LG, Vizio, set-top box and PlayStation apps: 1,766 CTV apps.
- Store listings return nothing for most of these bundles, so app-ads.txt is found on the OpenSincera publisher domain.
- Publisher lookups are shared across apps and cached for 7 days. A first full run takes roughly 2,500 calls (about 30 minutes), inside the 30,000/day limit.

## What gets checked

**Apps (100 points)**: file served correctly (20), syntax and duplicates (15), OWNERDOMAIN and certification IDs (10), sellers.json verification of every line plus DIRECT domain match (35), ads.cert key in DNS (10), reseller share (10).
Caps: no app-ads.txt is F; under 50% of lines verified is C at best; no ads.cert key is A at best.

**Sellers (100 points)**: sellers.json valid (25), contact_email/version/identifiers (15), share not confidential (25), publisher entries with domains (15), unique seller IDs (5), ads.cert (10), how often app lines match (5).

The app-ads.txt host comes from the developer website on the store listing (falls back to the OpenSincera publisher domain), tried at the host and then its root domain, as the IAB spec says.
ads.cert looks for `_adscert.<domain>` (`v=adcrtd k=x25519 ... p=`) and follows a `_delivery._adscert.<domain>` delegation (`v=adpf a=`).

Change weights and caps in `crawler/score.py`. If an SSP keeps its sellers.json somewhere other than `https://<domain>/sellers.json`, add it to `SELLERS_URL_OVERRIDES` in `crawler/checks.py`.

## Local run

```
pip install -r requirements.txt
OPENSINCERA_API_KEY=... python crawler/crawl.py --seeds crawler/seeds.csv --discover --max-apps 100
cd docs && python -m http.server
```

Tests (offline): `python tests/test_pipeline.py`. Demo data: `python tests/make_demo.py`.
