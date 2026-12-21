"""Scoring rules (0-100) and letter grades, SSL Labs style: points plus grade caps."""
from typing import Any, Dict, List

GRADE_ORDER = ["A+", "A", "B", "C", "D", "F"]


def letter(score: float) -> str:
    if score >= 90: return "A+"
    if score >= 80: return "A"
    if score >= 65: return "B"
    if score >= 50: return "C"
    if score >= 35: return "D"
    return "F"


def cap(grade: str, ceiling: str) -> str:
    return grade if GRADE_ORDER.index(grade) >= GRADE_ORDER.index(ceiling) else ceiling


def score_app(ads: Dict[str, Any], statuses: List[str], adscert: Dict[str, Any]) -> Dict[str, Any]:
    checks, caps, issues = {}, [], []
    if not ads.get("found"):
        return {"score": 0, "grade": "F", "checks": {"app_ads_txt": 0},
                "caps": ["No app-ads.txt found"], "issues": ["app-ads.txt missing or unreachable"]}

    # 1. Availability (20)
    avail = 20
    if not ads["is_text_plain"]:
        avail -= 5; issues.append(f"Served as '{ads['content_type'] or 'unknown'}', not text/plain")
    if ads["offsite_redirect"]:
        avail -= 5; issues.append("Redirects to a different domain")
    if not ads["https"]:
        avail -= 5; issues.append("Not served over HTTPS")
    checks["availability"] = avail

    # 2. Syntax (15)
    n_rec, n_err = len(ads["records"]), len(ads["errors"])
    valid_ratio = n_rec / (n_rec + n_err) if (n_rec + n_err) else 0
    syntax = 15 * valid_ratio - min(ads["duplicates"], 5)
    checks["syntax"] = round(max(syntax, 0), 1)
    if n_err: issues.append(f"{n_err} malformed line(s)")
    if ads["duplicates"]: issues.append(f"{ads['duplicates']} duplicate line(s)")
    if n_rec == 0:
        caps.append("No valid seller records"); issues.append("No valid seller records")

    # 3. Declarations (10)
    owner = 6 if ads["variables"].get("OWNERDOMAIN") else 0
    caid_ratio = sum(1 for r in ads["records"] if r["caid"]) / n_rec if n_rec else 0
    checks["declarations"] = round(owner + 4 * caid_ratio, 1)
    if not owner: issues.append("No OWNERDOMAIN declared")
    if caid_ratio < 0.5: issues.append(f"Only {caid_ratio:.0%} of lines carry a certification authority ID")

    # 4. sellers.json verification (35)
    checkable = [s for s in statuses if s not in ("unchecked",)]
    good = {"verified", "verified_domain_match", "verified_domain_mismatch", "confidential"}
    ver_ratio = sum(s in good for s in checkable) / len(checkable) if checkable else 0
    direct = [s for s in checkable if s.startswith("verified_domain")]
    dm_ratio = sum(s == "verified_domain_match" for s in direct) / len(direct) if direct else 0
    checks["sellers_json"] = round(25 * ver_ratio + 10 * dm_ratio, 1)
    for k, label in (("seller_id_not_found", "seller ID not in sellers.json"),
                     ("type_mismatch", "relationship conflicts with seller_type"),
                     ("no_sellers_json", "ad system has no valid sellers.json")):
        c = statuses.count(k)
        if c: issues.append(f"{c} line(s): {label}")
    mism = statuses.count("verified_domain_mismatch")
    if mism: issues.append(f"{mism} DIRECT line(s) where sellers.json domain differs from the app's domain")
    if checkable and ver_ratio < 0.5:
        caps.append("Under 50% of lines verify in sellers.json (max C)")

    # 5. ads.cert (10)
    checks["ads_cert"] = 10 if adscert.get("valid") else (3 if adscert.get("policy_record") else 0)
    if not adscert.get("valid"):
        caps.append("No ads.cert key (A+ requires one)")
        issues.append("No valid ads.cert record")

    # 6. Supply path hygiene (10): reseller share of lines
    res_ratio = sum(r["rel"] == "RESELLER" for r in ads["records"]) / n_rec if n_rec else 1
    checks["path_hygiene"] = round(10 * min(1, max(0, (0.95 - res_ratio) / 0.45)), 1)
    if res_ratio > 0.8: issues.append(f"{res_ratio:.0%} of lines are RESELLER")

    total = round(sum(checks.values()), 1)
    grade = letter(total)
    if n_rec == 0: grade = "F"
    if checkable and ver_ratio < 0.5: grade = cap(grade, "C")
    if not adscert.get("valid") and grade == "A+": grade = "A"
    return {"score": total, "grade": grade, "checks": checks, "caps": caps, "issues": issues,
            "stats": {"lines": n_rec, "errors": n_err, "direct": n_rec - round(res_ratio * n_rec),
                      "reseller_ratio": round(res_ratio, 3), "verified_ratio": round(ver_ratio, 3),
                      "domain_match_ratio": round(dm_ratio, 3), "caid_ratio": round(caid_ratio, 3)}}


def score_seller(sj: Dict[str, Any], adscert: Dict[str, Any], match_ratio: float) -> Dict[str, Any]:
    checks, issues, caps = {}, [], []
    if not sj.get("ok"):
        return {"score": 0, "grade": "F", "checks": {"sellers_json": 0},
                "caps": ["sellers.json missing or invalid"],
                "issues": [f"sellers.json: {sj.get('error')}"]}
    checks["availability"] = 25
    meta = 5 * sj["has_contact_email"] + 5 * sj["has_version"] + 5 * sj["has_identifiers"]
    checks["metadata"] = meta
    for k, lbl in (("has_contact_email", "contact_email"), ("has_version", "version"),
                   ("has_identifiers", "identifiers")):
        if not sj[k]: issues.append(f"Missing {lbl}")
    checks["transparency"] = round(25 * (1 - sj["confidential_ratio"]), 1)
    if sj["confidential_ratio"] > 0.1:
        issues.append(f"{sj['confidential_ratio']:.0%} of sellers are confidential")
    checks["publisher_domains"] = round(15 * sj["publisher_domain_ratio"], 1)
    if sj["publisher_domain_ratio"] < 0.9:
        issues.append(f"{1 - sj['publisher_domain_ratio']:.0%} of publisher sellers have no domain")
    checks["unique_ids"] = 5 if not sj["duplicate_ids"] else 0
    if sj["duplicate_ids"]: issues.append(f"{sj['duplicate_ids']} duplicate seller IDs")
    checks["ads_cert"] = 10 if adscert.get("valid") else 0
    if not adscert.get("valid"):
        issues.append("No valid ads.cert record"); caps.append("No ads.cert key (A+ requires one)")
    checks["app_line_match"] = round(5 * match_ratio, 1)
    total = round(sum(checks.values()), 1)
    grade = letter(total)
    if not adscert.get("valid") and grade == "A+": grade = "A"
    return {"score": total, "grade": grade, "checks": checks, "caps": caps, "issues": issues}
