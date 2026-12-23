"""Study the fixed copy: what is missing, odd or contradictory, and can it answer the questions?

    python -m property_platform.profile

Only reads the saved files. The figures in docs/DATA_REPORT.md come from this.
"""

from __future__ import annotations

import json

import pandas as pd

from property_platform.download import RAW, latest
from property_platform.sources import SINCE, SOURCES

_VIOLATION_DATES = ["inspectiondate", "approveddate", "originalcertifybydate", "originalcorrectbydate", "newcertifybydate",
                   "newcorrectbydate", "certifieddate", "novissueddate", "currentstatusdate"]
DATES = {
    "violations": _VIOLATION_DATES, "older_open_violations": _VIOLATION_DATES,
    "problems": ["received_date", "complaint_status_date", "problem_status_date"],
    "contractor_orders": ["omocreatedate", "omoawarddate"], "handyman_orders": ["hwocreatedate", "datetransferdof"],
    "buildings": []}
AMOUNTS = {"contractor_orders": ["omoawardamount", "netchangeorders"],
           "handyman_orders": ["hwoapprovedamount", "salestax", "adminfee", "chargeamount"]}


def load(name: str, day: str) -> pd.DataFrame:
    parts = sorted((RAW / day / name).glob("part-*.csv.gz"))
    frame = pd.concat([pd.read_csv(p, dtype=str, keep_default_na=False, na_values=[""]) for p in parts], ignore_index=True)
    for column in DATES[name]:
        frame[column] = pd.to_datetime(frame[column], errors="coerce")
    for column in AMOUNTS.get(name, []):
        frame[column] = pd.to_numeric(frame[column])
    return frame


def counts(series: pd.Series, top: int = 12) -> dict:
    return {str(k): int(v) for k, v in series.fillna("(empty)").value_counts().head(top).items()}


def by_month(dates: pd.Series, amounts: pd.Series | None = None) -> dict:
    months = dates.dt.strftime("%Y-%m")
    found = months.value_counts().sort_index() if amounts is None else amounts.groupby(months).sum().round(2)
    return {k: float(v) for k, v in found.items()}


def basics(name: str, frame: pd.DataFrame, today: pd.Timestamp) -> dict:
    return {"rows": len(frame), "repeated_keys": int(frame[SOURCES[name].key].duplicated().sum()),
            "empty_pct": {c: round(100 * float(v), 1) for c, v in frame.isna().mean().items() if v > 0},
            "dates": {c: {"first": str(frame[c].min().date()), "last": str(frame[c].max().date()),
                          "after_today": int((frame[c] >= today).sum())} for c in DATES[name]}}


def violations(v: pd.DataFrame, today: pd.Timestamp) -> dict:
    is_open = v.violationstatus.eq("Open")
    due = v.newcorrectbydate.fillna(v.originalcorrectbydate)
    late = is_open & (due < today)
    closed = v[~is_open]
    days = (closed.currentstatusdate - closed.inspectiondate).dt.days
    return {
        "status_by_class": pd.crosstab(v["class"], v.violationstatus).to_dict("index"),
        "statuses_open": counts(v.currentstatus[is_open], 25), "statuses_closed": counts(v.currentstatus[~is_open], 25),
        "no_due_date_by_class": counts(v["class"][due.isna()]),
        "days_from_inspection_to_due": {k: {str(int(d)): int(n) for d, n in g.value_counts().head(6).items()} for k, g in
                                        (due - v.inspectiondate).dt.days.dropna().groupby(v["class"])},
        "due_before_inspection": int((due < v.inspectiondate).sum()),
        "moved_due_date": int(v.newcorrectbydate.notna().sum()),
        "late": int(late.sum()), "late_by_class": counts(v["class"][late]),
        "late_but_certified": int((late & v.certifieddate.notna()).sum()), "late_statuses": counts(v.currentstatus[late], 20),
        "open_not_due": int((is_open & (due >= today)).sum()),
        "due_in_next_30_days": int((is_open & (due >= today) & (due < today + pd.Timedelta(days=30))).sum()),
        "late_buildings": int(v.buildingid[late].nunique()),
        "late_C_top_buildings": counts(v.buildingid[late & v["class"].eq("C")], 5),
        "closed_days": {q: float(days.quantile(q)) for q in (0.1, 0.5, 0.9)}, "closed_before_inspection": int((days < 0).sum()),
        "order_numbers": int(v.ordernumber.nunique()), "by_month": by_month(v.inspectiondate)}


def orders(c: pd.DataFrame) -> dict:
    done = c.omostatusreason.eq("OMO Completed")
    final = c.omoawardamount.fillna(0) + c.netchangeorders.fillna(0)
    days = (c.omoawarddate - c.omocreatedate).dt.days
    return {
        "reasons": {str(k): [int(g.size), round(float(final[g.index].sum()), 2)] for k, g in
                    c.omostatusreason.fillna("(empty)").groupby(c.omostatusreason.fillna("(empty)"))},
        "empty_reason_by_month": by_month(c.omocreatedate[c.omostatusreason.isna()]),
        "completed_share_by_month": {k: round(float(x), 3) for k, x in
                                     done.groupby(c.omocreatedate.dt.strftime("%Y-%m")).mean().items()},
        "completed": int(done.sum()), "completed_award": round(float(c.omoawardamount[done].sum()), 2),
        "completed_changes": round(float(c.netchangeorders[done].sum()), 2), "completed_final": round(float(final[done].sum()), 2),
        "one_dollar": int(c.omoawardamount.eq(1).sum()), "one_dollar_types": counts(c.worktypegeneral[c.omoawardamount.eq(1)]),
        "zero": int(c.omoawardamount.eq(0).sum()), "empty_amount": int(c.omoawardamount.isna().sum()),
        "negative_final": int((final < 0).sum()), "service_charge": counts(c.servicechargeflag),
        "service_charge_completed": counts(c.servicechargeflag[done]), "days_to_award": days.describe().round(1).to_dict(),
        "amounts_completed": final[done].describe(percentiles=[.5, .9, .99]).round(0).to_dict(),
        "types_completed": {k: [int(g.size), round(float(g.sum()), 2)] for k, g in final[done].groupby(c.worktypegeneral)},
        "cost_by_month": by_month(c.omocreatedate[done], final[done]),
        "biggest": c.assign(final=final)[done].nlargest(6, "final")[["omocreatedate", "worktypegeneral", "final"]]
        .astype(str).values.tolist(), "types": counts(c.worktypegeneral, 20), "aep": counts(c.isaep)}


def problems(p: pd.DataFrame) -> dict:
    days = (p.problem_status_date - p.received_date).dt.days
    return {"complaints": int(p.complaint_id.nunique()), "types": counts(p.type), "categories": counts(p.major_category, 25),
            "status": counts(p.problem_status), "status_pairs": counts(p.complaint_status + "/" + p.problem_status),
            "duplicate_flag": counts(p.problem_duplicate_flag), "closed_days": days.quantile([.1, .5, .9]).to_dict(),
            "status_before_received": int((days < 0).sum()), "by_month": by_month(p.received_date)}


def main() -> int:
    day = latest()
    today = pd.Timestamp(day)
    tables = {name: load(name, day) for name in SOURCES}
    v, p, c, h, b = (tables[n] for n in ("violations", "problems", "contractor_orders", "handyman_orders", "buildings"))
    old = tables["older_open_violations"]
    old_late = old[old.newcorrectbydate.fillna(old.originalcorrectbydate) < today]
    known = set(b.buildingid)
    used = {"violations": v.buildingid, "older_open_violations": old.buildingid, "problems": p.building_id,
            "contractor_orders": c.buildingid, "handyman_orders": h.buildingid}
    report = {
        "day": day, "since": SINCE, "basics": {n: basics(n, t, today) for n, t in tables.items()},
        "violations": violations(v, today),
        "older_open_violations": {"late": len(old_late), "late_by_class": counts(old_late["class"]),
                                  "first": str(old.inspectiondate.min().date())},
        "contractor_orders": orders(c), "problems": problems(p),
        "handyman_orders": {"reasons": counts(h.hwostatusreason), "charged": round(float(h.chargeamount.sum()), 2),
                            "approved": round(float(h.hwoapprovedamount.sum()), 2), "by_month": by_month(h.hwocreatedate)},
        "buildings": {"status": counts(b.recordstatus), "lifecycle": counts(b.lifecycle),
                      "program": counts(b.managementprogram),
                      "no_home_count": int((b.legalclassa.fillna("0").astype(float) + b.legalclassb.fillna("0").astype(float))
                                           .eq(0).sum())},
        "links": {n: {"buildings": int(s.nunique()), "rows_not_in_list": int((~s.isin(known)).sum())} for n, s in used.items()},
        "ordered_buildings_with_violation": round(float(c.buildingid.isin(set(v.buildingid)).mean()), 3)}
    print(json.dumps(report, indent=1, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
