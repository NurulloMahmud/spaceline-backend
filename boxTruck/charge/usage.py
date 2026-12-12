"""Monthly usage pricing: a fixed platform fee plus a fee per load.

A month's bill = ``USAGE_BILLING_BASE_CENTS`` + ``USAGE_BILLING_PER_LOAD_CENTS`` x billable loads,
where the loads are those *created* in that calendar month in ``USAGE_BILLING_TZ`` (Chicago).
Every status counts (TONU included) except Rejected.

This module only counts; charging lives in ``charge.runner``.
"""
from dataclasses import dataclass, field
from datetime import date, datetime
from zoneinfo import ZoneInfo

from django.conf import settings

from billing.models import Load

REJECTED = "rejected"
TONU = "tonu"


def tz():
    return ZoneInfo(settings.USAGE_BILLING_TZ)


# -- periods ("YYYY-MM") ----------------------------------------------------------------


def parse_period(p):
    y, m = str(p).split("-")
    return int(y), int(m)


def fmt_period(y, m):
    return f"{y:04d}-{m:02d}"


def shift(p, months):
    y, m = parse_period(p)
    i = y * 12 + (m - 1) + months
    return fmt_period(i // 12, i % 12 + 1)


def period_of(dt):
    local = dt.astimezone(tz())
    return fmt_period(local.year, local.month)


def period_bounds(p):
    """[start, end) of the month as aware datetimes in the billing timezone."""
    y, m = parse_period(p)
    ny, nm = parse_period(shift(p, 1))
    return datetime(y, m, 1, tzinfo=tz()), datetime(ny, nm, 1, tzinfo=tz())


def periods_between(first, last):
    """Inclusive, oldest first. Empty when ``first`` is after ``last``."""
    out, p = [], first
    while p <= last:
        out.append(p)
        p = shift(p, 1)
    return out


def charge_date(p):
    """The day a month is billed: ``USAGE_BILLING_CHARGE_DAY`` of the following month."""
    y, m = parse_period(shift(p, 1))
    return date(y, m, settings.USAGE_BILLING_CHARGE_DAY)


def amount_for(billable):
    return settings.USAGE_BILLING_BASE_CENTS + settings.USAGE_BILLING_PER_LOAD_CENTS * billable


# -- counting ----------------------------------------------------------------------------


@dataclass
class Usage:
    period: str
    billable_ids: list = field(default_factory=list)
    rejected_ids: list = field(default_factory=list)
    tonu_ids: list = field(default_factory=list)

    @property
    def total(self):
        return len(self.billable_ids) + len(self.rejected_ids)

    @property
    def billable(self):
        return len(self.billable_ids)

    @property
    def rejected(self):
        return len(self.rejected_ids)

    @property
    def tonu(self):
        return len(self.tonu_ids)

    @property
    def amount(self):
        return amount_for(self.billable)

    def ids(self, group):
        """Load ids behind one of the counts. TONU loads are part of ``billable``."""
        if group == "billable":
            return self.billable_ids
        if group == "rejected":
            return self.rejected_ids
        if group == "tonu":
            return self.tonu_ids
        return self.billable_ids + self.rejected_ids


def loads_in(p):
    start, end = period_bounds(p)
    return Load.objects.filter(created_at__gte=start, created_at__lt=end)


def count_usage(p):
    usage = Usage(period=p)
    rows = loads_in(p).order_by("id").values_list("id", "status__name")
    for load_id, status_name in rows:
        name = (status_name or "").strip().lower()
        if name == REJECTED:
            usage.rejected_ids.append(load_id)
            continue
        usage.billable_ids.append(load_id)
        if name == TONU:
            usage.tonu_ids.append(load_id)
    return usage
