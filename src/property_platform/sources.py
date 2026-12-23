"""The city datasets this project uses, and exactly which part of each."""

from __future__ import annotations

from dataclasses import dataclass

SITE = "https://data.cityofnewyork.us"
SINCE = "2024-01-01"


@dataclass(frozen=True)
class Source:
    name: str
    dataset: str            # the city's dataset ID
    key: str                # unique number; pages are read in this order
    columns: tuple[str, ...]
    area: str               # the Bronx, in this dataset's own spelling
    date: str | None = None  # only rows from SINCE up to the snapshot day; None takes every row

    def where(self, before: str) -> str:
        """`before` is the snapshot day. That day is left out, because it isn't over yet."""
        if self.date is None:
            return self.area
        return f"{self.area} AND {self.date} >= '{SINCE}' AND {self.date} < '{before}'"


_VIOLATION = ("violationid", "buildingid", "class", "inspectiondate", "approveddate", "originalcertifybydate",
              "originalcorrectbydate", "newcertifybydate", "newcorrectbydate", "certifieddate", "ordernumber",
              "novissueddate", "currentstatus", "currentstatusdate", "novtype", "violationstatus", "rentimpairing")

# Left out on purpose: apartment numbers, the free text that can contain them, and whether a tenant was anonymous.
SOURCES = {s.name: s for s in (
    Source("violations", "wvxf-dwi5", "violationid",
           _VIOLATION, "boroid = 2", "inspectiondate"),
    # Almost half of everything overdue is older than SINCE. Without these, no overdue count would be right.
    Source("older_open_violations", "wvxf-dwi5", "violationid",
           _VIOLATION, f"boroid = 2 AND inspectiondate < '{SINCE}' AND violationstatus = 'Open'"),
    Source("problems", "ygpa-z7cr", "problem_id",
           ("problem_id", "complaint_id", "building_id", "received_date", "unit_type", "space_type", "type",
            "major_category", "minor_category", "problem_code", "complaint_status", "complaint_status_date",
            "problem_status", "problem_status_date", "problem_duplicate_flag"),
           "borough = 'BRONX'", "received_date"),
    Source("contractor_orders", "mdbu-nrqn", "omoid",
           ("omoid", "omonumber", "buildingid", "lifecycle", "worktypegeneral", "omostatusreason", "omoawardamount",
            "netchangeorders", "omocreatedate", "omoawarddate", "isaep", "iscommercialdemolition", "servicechargeflag"),
           "boro_id = 2", "omocreatedate"),
    Source("handyman_orders", "sbnd-xujn", "hwoid",
           ("hwoid", "hwonumber", "buildingid", "lifecycle", "worktypegeneral", "hwostatusreason", "hwocreatedate",
            "isaep", "iscommercialdemolition", "hwoapprovedamount", "salestax", "adminfee", "chargeamount",
            "datetransferdof"),
           "boroid = 2", "hwocreatedate"),
    Source("buildings", "kj4p-ruqc", "buildingid",
           ("buildingid", "housenumber", "streetname", "zip", "bin", "communityboard", "managementprogram",
            "dobbuildingclass", "legalstories", "legalclassa", "legalclassb", "registrationid", "lifecycle",
            "recordstatus"),
           "boroid = 2"),
)}
