"""The usage-billing run: freeze closed months into invoices and charge them.

Meant to run often (hourly cron); every step is safe to repeat:

* From ``CHARGE_HOUR`` on ``CHARGE_DAY`` (billing timezone) the previous month gets an
  invoice. Months from ``START_PERIOD`` that never got one (e.g. the backlog before the first
  run) get one on the next run.
* An unpaid invoice gets at most one card attempt per billing-timezone day, and at most
  ``MAX_ATTEMPTS`` declined attempts in all: the 3rd, then retries on the 4th, 5th and 6th.
  After that it is ``failed`` until someone runs ``run_usage_billing --retry YYYY-MM``.
* No card on file is not an attempt: the invoice waits as ``awaiting_card`` and is charged on
  the first run after a card is added, with the full set of attempts still ahead of it.
* A billing/Stripe outage is not an attempt either; the next run tries again with the same
  idempotency key, so a charge that did go through is returned, never repeated.
"""
import logging
from dataclasses import dataclass, field

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from users.models import Company

from .client import BillingError, client
from .models import UsageInvoice
from .usage import count_usage, period_of, periods_between, shift, tz

logger = logging.getLogger(__name__)

# billing's charge statuses -> what the invoice becomes. requires_action counts as declined:
# nobody is there to authenticate an off-session charge.
_DECLINED = {"failed", "canceled", "requires_action"}
_PENDING = {"created", "processing"}
_OPEN = [UsageInvoice.Status.DUE, UsageInvoice.Status.AWAITING_CARD, UsageInvoice.Status.PROCESSING]


@dataclass
class RunReport:
    created: list = field(default_factory=list)
    paid: list = field(default_factory=list)
    declined: list = field(default_factory=list)
    awaiting_card: list = field(default_factory=list)
    processing: list = field(default_factory=list)
    errors: list = field(default_factory=list)
    skipped: list = field(default_factory=list)

    def lines(self):
        for name in ("created", "paid", "declined", "awaiting_card", "processing", "errors", "skipped"):
            items = getattr(self, name)
            if items:
                yield f"{name}: {', '.join(items)}"


def billable_periods(now):
    """Closed months that should have an invoice by ``now``, oldest first."""
    local = now.astimezone(tz())
    last = shift(period_of(now), -1)
    before_charge_time = (local.day, local.hour) < (
        settings.USAGE_BILLING_CHARGE_DAY,
        settings.USAGE_BILLING_CHARGE_HOUR,
    )
    if before_charge_time:
        last = shift(last, -1)
    return periods_between(settings.USAGE_BILLING_START_PERIOD, last)


def ensure_invoices(now, report):
    existing = set(UsageInvoice.objects.values_list("period", flat=True))
    for p in billable_periods(now):
        if p in existing:
            continue
        u = count_usage(p)
        _, created = UsageInvoice.objects.get_or_create(
            period=p,
            defaults=dict(
                total_loads=u.total,
                billable_loads=u.billable,
                rejected_loads=u.rejected,
                tonu_loads=u.tonu,
                load_ids={"billable": u.billable_ids, "rejected": u.rejected_ids, "tonu": u.tonu_ids},
                base_amount=settings.USAGE_BILLING_BASE_CENTS,
                per_load_amount=settings.USAGE_BILLING_PER_LOAD_CENTS,
                amount=u.amount,
                currency=settings.USAGE_BILLING_CURRENCY,
            ),
        )
        if created:
            report.created.append(f"{p} ${u.amount / 100:.2f} ({u.billable} loads)")


def _description(inv):
    return (
        f"Spaceline {inv.period}: platform ${inv.base_amount / 100:.0f}"
        f" + {inv.billable_loads} loads x ${inv.per_load_amount / 100:.2f}"
    )


def _apply_charge(inv, charge, now, report):
    """Move the invoice to match a charge billing returned (new or re-read)."""
    inv.billing_charge_id = str(charge.get("id") or inv.billing_charge_id)
    st = str(charge.get("status") or "").lower()
    if st == "succeeded":
        inv.status = UsageInvoice.Status.PAID
        inv.paid_at = now
        inv.last_error = ""
        report.paid.append(inv.period)
    elif st in _PENDING:
        inv.status = UsageInvoice.Status.PROCESSING
        report.processing.append(inv.period)
    else:
        if st not in _DECLINED:
            logger.warning("usage billing %s: unexpected charge status %r", inv.period, st)
        inv.last_error = charge.get("failure_message") or charge.get("failure_code") or st
        exhausted = inv.attempts >= settings.USAGE_BILLING_MAX_ATTEMPTS
        inv.status = UsageInvoice.Status.FAILED if exhausted else UsageInvoice.Status.DUE
        report.declined.append(
            f"{inv.period} (attempt {inv.attempts}/{settings.USAGE_BILLING_MAX_ATTEMPTS}: {inv.last_error})"
        )


def _attempt(inv, company, now, today, report):
    try:
        charge = client.create_charge(
            str(company.id),
            amount=inv.amount,
            currency=inv.currency,
            idempotency_key=inv.idempotency_key,
            period=inv.period,
            description=_description(inv),
            metadata={
                "source": "spaceline_usage",
                "billable_loads": inv.billable_loads,
                "rejected_loads": inv.rejected_loads,
                "tonu_loads": inv.tonu_loads,
            },
            email=company.email or None,
            name=company.name or None,
        )
    except BillingError as exc:
        detail = exc.detail if isinstance(exc.detail, dict) else {}
        if exc.status_code == 422 and detail.get("code") == "no_card_on_file":
            inv.status = UsageInvoice.Status.AWAITING_CARD
            inv.last_error = "No card on file"
            report.awaiting_card.append(inv.period)
        else:
            inv.last_error = f"billing {exc.status_code}: {exc.detail}"
            report.errors.append(f"{inv.period} ({inv.last_error})")
        return

    inv.charge_seq += 1
    inv.attempts += 1
    inv.last_attempt_on = today
    inv.last_attempt_at = now
    _apply_charge(inv, charge, now, report)


def _refresh(inv, now, report):
    try:
        charge = client.get_charge(inv.billing_charge_id)
    except BillingError as exc:
        inv.last_error = f"billing {exc.status_code}: {exc.detail}"
        report.errors.append(f"{inv.period} ({inv.last_error})")
        return
    _apply_charge(inv, charge, now, report)


def charge_open_invoices(now, report):
    company = Company.current()
    today = now.astimezone(tz()).date()
    for period in UsageInvoice.objects.filter(status__in=_OPEN).order_by("period").values_list("period", flat=True):
        with transaction.atomic():
            inv = (
                UsageInvoice.objects.select_for_update(skip_locked=True)
                .filter(period=period, status__in=_OPEN)
                .first()
            )
            if inv is None:  # another run has it
                continue
            if inv.status == UsageInvoice.Status.PROCESSING and inv.billing_charge_id:
                _refresh(inv, now, report)
            elif inv.last_attempt_on == today:
                report.skipped.append(f"{inv.period} (already tried today)")
                continue
            else:
                _attempt(inv, company, now, today, report)
            inv.save()


def run(now=None, *, charge=True):
    """One pass. ``charge=False`` only freezes invoices (nothing is sent to billing)."""
    now = now or timezone.now()
    report = RunReport()
    local = now.astimezone(tz())
    if local.hour < settings.USAGE_BILLING_CHARGE_HOUR:
        report.skipped.append(f"before {settings.USAGE_BILLING_CHARGE_HOUR}:00 {settings.USAGE_BILLING_TZ}")
        return report
    ensure_invoices(now, report)
    if charge:
        charge_open_invoices(now, report)
    return report


def reopen(period):
    """Give a ``failed`` invoice a fresh set of attempts, starting with the next run."""
    inv = UsageInvoice.objects.get(period=period)
    if inv.status != UsageInvoice.Status.FAILED:
        raise ValueError(f"{period} is {inv.status}, only a failed invoice can be retried")
    inv.status = UsageInvoice.Status.DUE
    inv.attempts = 0
    inv.last_attempt_on = None
    inv.save(update_fields=["status", "attempts", "last_attempt_on", "updated_at"])
    return inv

