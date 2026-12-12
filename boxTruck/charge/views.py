"""Frontend-facing billing endpoints.

Every view: authenticate the JWT user -> resolve the paying company -> call the billing
service with our API key -> return its JSON. The frontend never calls billing directly and
never sees ``BILLING_API_KEY``.

Payer identity (``external_user_id`` in billing) = the company id. All users share one
payment method and one transaction history.
"""
import logging

from django.conf import settings
from rest_framework import status, views
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from django.utils import timezone
from rest_framework.response import Response

from billing.models import Load
from users.models import Company

from . import usage
from .client import BillingError, client
from .models import UsageInvoice
from .permissions import CanManageBilling
from .serializers import CardSetupRequestSerializer, TransactionQuerySerializer, UsageLoadsQuerySerializer

logger = logging.getLogger(__name__)


def _company(request):
    return Company.current()


def _external_id(request):
    return str(_company(request).id)


def _is_unknown_payer(exc):
    return exc.status_code == 404 and "unknown external_user_id" in str(exc.detail)


def _billing(fn, *, empty_on_new_payer=None):
    """Call the billing client and turn BillingError into a matching DRF Response.

    A company that has never touched billing has no payer record yet — for read views we return
    ``empty_on_new_payer`` (an empty list / a blank summary) so the frontend gets one stable
    shape instead of a 404.
    """
    try:
        return Response(fn())
    except BillingError as exc:
        if empty_on_new_payer is not None and _is_unknown_payer(exc):
            return Response(empty_on_new_payer)
        code = exc.status_code if 400 <= exc.status_code < 600 else status.HTTP_502_BAD_GATEWAY
        detail = exc.detail if isinstance(exc.detail, dict) else {"detail": exc.detail}
        return Response(detail, status=code)


class SummaryView(views.APIView):
    """GET /api/charge/summary/ — dashboard header: default card, card count, active plans,
    next charge, lifetime paid."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        eid = _external_id(request)
        return _billing(
            lambda: client.summary(eid),
            empty_on_new_payer={
                "external_user_id": eid,
                "has_card": False,
                "cards_count": 0,
                "default_card": None,
                "active_recurring_count": 0,
                "next_charge": None,
                "lifetime_paid": [],
            },
        )


class UpcomingView(views.APIView):
    """GET /api/charge/upcoming/ — charges the company will be billed (next date + amount)."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        eid = _external_id(request)
        return _billing(lambda: client.upcoming(eid), empty_on_new_payer=[])


class TransactionsView(views.APIView):
    """GET /api/charge/transactions/?type=&period=YYYY-MM&limit=&offset= — the paid ledger."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        q = TransactionQuerySerializer(data=request.query_params)
        q.is_valid(raise_exception=True)
        eid = _external_id(request)
        return _billing(
            lambda: client.transactions(eid, **q.validated_data), empty_on_new_payer=[]
        )


class RecurringView(views.APIView):
    """GET /api/charge/recurring/ — the company's recurring plans (read-only here; plans are
    managed by the billing owner, not the tenant)."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        eid = _external_id(request)
        status_ = request.query_params.get("status")
        return _billing(
            lambda: client.recurring(eid, status=status_), empty_on_new_payer=[]
        )


class CardsView(views.APIView):
    """GET  /api/charge/cards/         — list active cards
    POST /api/charge/cards/setup/    (see CardSetupView) — add a card"""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        eid = _external_id(request)
        return _billing(lambda: client.list_cards(eid), empty_on_new_payer=[])


class CardSetupView(views.APIView):
    """POST /api/charge/cards/setup/ — start a Stripe-hosted card capture.

    Returns ``checkout_url``; the frontend redirects the browser there. Stripe returns the user
    to ``return_url`` with ``?billing_setup_session=<id>&checkout_session_id=cs_...`` — the card
    is only confirmed saved once GET /api/charge/cards/setup/<id>/ reports ``completed``.
    """

    permission_classes = [CanManageBilling]

    def post(self, request):
        body = CardSetupRequestSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        company = _company(request)
        return_url = body.validated_data.get("return_url") or settings.BILLING_CARD_RETURN_URL
        return _billing(
            lambda: client.create_card_setup_session(
                str(company.id),
                return_url=return_url,
                email=company.email or None,
                name=company.name or None,
                client_reference=body.validated_data.get("client_reference"),
            )
        )


class CardSetupStatusView(views.APIView):
    """GET /api/charge/cards/setup/<session_id>/ — poll after the Stripe redirect."""

    permission_classes = [IsAuthenticated]

    def get(self, request, session_id):
        _external_id(request)  # ensure the caller has a company
        return _billing(lambda: client.get_card_setup_session(session_id))


class CardDefaultView(views.APIView):
    """POST /api/charge/cards/<card_id>/default/ — make this card the one recurring charges use."""

    permission_classes = [CanManageBilling]

    def post(self, request, card_id):
        eid = _external_id(request)
        return _billing(lambda: client.set_default_card(eid, card_id))


class CardDeleteView(views.APIView):
    """DELETE /api/charge/cards/<card_id>/ — detach a card."""

    permission_classes = [CanManageBilling]

    def delete(self, request, card_id):
        eid = _external_id(request)
        return _billing(lambda: client.delete_card(eid, card_id))


# -- usage billing (computed here, charged through billing by charge.runner) ------------------


def _pricing():
    return {
        "base_amount": settings.USAGE_BILLING_BASE_CENTS,
        "per_load_amount": settings.USAGE_BILLING_PER_LOAD_CENTS,
        "currency": settings.USAGE_BILLING_CURRENCY,
        "timezone": settings.USAGE_BILLING_TZ,
        "charge_day": settings.USAGE_BILLING_CHARGE_DAY,
        "charge_hour": settings.USAGE_BILLING_CHARGE_HOUR,
        "max_attempts": settings.USAGE_BILLING_MAX_ATTEMPTS,
        "start_period": settings.USAGE_BILLING_START_PERIOD,
    }


def _month_row(p, current, inv=None):
    """One month for the frontend. Invoiced months show their frozen snapshot; the rest are
    counted live (the current month is a running estimate)."""
    row = {"period": p, "charge_date": usage.charge_date(p).isoformat(), "is_current": p == current}
    if inv is not None:
        row.update(
            total_loads=inv.total_loads,
            billable_loads=inv.billable_loads,
            rejected_loads=inv.rejected_loads,
            tonu_loads=inv.tonu_loads,
            base_amount=inv.base_amount,
            per_load_amount=inv.per_load_amount,
            amount=inv.amount,
            currency=inv.currency,
            status=inv.status,
            attempts=inv.attempts,
            last_attempt_at=inv.last_attempt_at,
            last_error=inv.last_error or None,
            paid_at=inv.paid_at,
            frozen=True,
        )
        return row
    u = usage.count_usage(p)
    row.update(
        total_loads=u.total,
        billable_loads=u.billable,
        rejected_loads=u.rejected,
        tonu_loads=u.tonu,
        base_amount=settings.USAGE_BILLING_BASE_CENTS,
        per_load_amount=settings.USAGE_BILLING_PER_LOAD_CENTS,
        amount=u.amount,
        currency=settings.USAGE_BILLING_CURRENCY,
        # in_progress: the month is still running; upcoming: closed, billed on charge_date
        status="in_progress" if p == current else "upcoming",
        attempts=0,
        last_attempt_at=None,
        last_error=None,
        paid_at=None,
        frozen=False,
    )
    return row


class UsageView(views.APIView):
    """GET /api/charge/usage/ — the usage bill per month, newest first, from the first billed
    month through the current one, plus the pricing it is worked out with."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        _company(request)
        current = usage.period_of(timezone.now())
        invoices = {i.period: i for i in UsageInvoice.objects.all()}
        periods = usage.periods_between(settings.USAGE_BILLING_START_PERIOD, current)
        months = [_month_row(p, current, invoices.get(p)) for p in reversed(periods)]
        return Response({"pricing": _pricing(), "months": months})


class UsageLoadsView(views.APIView):
    """GET /api/charge/usage/loads/?period=YYYY-MM&group=billable|rejected|tonu|all&limit=&offset=

    The loads behind one of a month's counts. For an invoiced month these are exactly the loads
    that were billed (the snapshot), even if a status changed since."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        _company(request)
        q = UsageLoadsQuerySerializer(data=request.query_params)
        q.is_valid(raise_exception=True)
        p, group = q.validated_data["period"], q.validated_data["group"]
        current = usage.period_of(timezone.now())
        if not (settings.USAGE_BILLING_START_PERIOD <= p <= current):
            raise ValidationError({"period": [f"Must be between {settings.USAGE_BILLING_START_PERIOD} and {current}."]})

        inv = UsageInvoice.objects.filter(period=p).first()
        if inv is not None:
            snap = inv.load_ids or {}
            billable, rejected = snap.get("billable", []), snap.get("rejected", [])
            ids = {"billable": billable, "rejected": rejected, "tonu": snap.get("tonu", []), "all": billable + rejected}[group]
        else:
            ids = usage.count_usage(p).ids(group)

        qs = (
            Load.objects.filter(id__in=ids)
            .select_related("status", "broker", "driver")
            .order_by("-created_at", "-id")
        )
        lim, off = q.validated_data["limit"], q.validated_data["offset"]
        rows = [
            {
                "id": l.id,
                "shipment": l.shipment,
                "load_number": l.load_number,
                "status": l.status.name if l.status else None,
                "broker": l.broker.name if l.broker else None,
                "driver": l.driver.full_name if l.driver else None,
                "pickup_date": l.pickup_date,
                "drop_date": l.drop_date,
                "created_at": l.created_at,
            }
            for l in qs[off: off + lim]
        ]
        # a billed load deleted since the snapshot is still counted in the bill, just not listable
        return Response({"period": p, "group": group, "frozen": inv is not None, "count": len(ids),
                         "listed": qs.count(), "results": rows})
