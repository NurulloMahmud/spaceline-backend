from datetime import datetime
from unittest import mock
from zoneinfo import ZoneInfo

from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from rest_framework.test import APIClient

from billing.models import Load, LoadStatus
from charge import runner
from charge.client import BillingError
from charge.models import UsageInvoice
from charge.usage import count_usage
from users.models import Company, CustomUser

CHI = ZoneInfo("America/Chicago")


def chi(*args):
    return datetime(*args, tzinfo=CHI)


def charge_resp(status, n=1, **kw):
    return {"id": f"00000000-0000-0000-0000-00000000000{n}", "status": status, **kw}


@override_settings(USAGE_BILLING_START_PERIOD="2026-11")
class UsageTestBase(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name="Spaceline", shipment_number="1000", email="ap@x.com")
        self.st = {n: LoadStatus.objects.create(name=n) for n in ["Delivered", "TONU", "Rejected", "Factored"]}

    def load(self, status, created):
        l = Load.objects.create(load_number=f"L{Load.objects.count()}", status=self.st[status] if status else None)
        Load.objects.filter(pk=l.pk).update(created_at=created)
        return l

    def november(self, delivered=3, tonu=1, rejected=2):
        for _ in range(delivered):
            self.load("Delivered", chi(2026, 11, 10, 12))
        for _ in range(tonu):
            self.load("TONU", chi(2026, 11, 11, 12))
        for _ in range(rejected):
            self.load("Rejected", chi(2026, 11, 12, 12))


class CountingTests(UsageTestBase):
    def test_counts_everything_but_rejected_and_tonu_is_billable(self):
        self.november(delivered=3, tonu=1, rejected=2)
        u = count_usage("2026-11")
        self.assertEqual((u.total, u.billable, u.rejected, u.tonu), (6, 4, 2, 1))
        self.assertEqual(u.amount, 30000 + 4 * 100)

    def test_month_edges_are_chicago_time(self):
        self.load("Delivered", chi(2026, 11, 1, 0, 0))      # first second of November
        self.load("Delivered", chi(2026, 10, 31, 23, 59))   # October in Chicago (Nov 1 UTC)
        self.load("Delivered", chi(2026, 12, 1, 0, 0))      # December
        self.load(None, chi(2026, 11, 30, 23, 59))          # no status still counts
        self.assertEqual(count_usage("2026-11").billable, 2)

    def test_empty_month_is_base_fee_only(self):
        self.assertEqual(count_usage("2026-11").amount, 30000)


class PeriodTests(UsageTestBase):
    def test_previous_month_is_invoiced_from_the_3rd_at_6(self):
        self.assertEqual(runner.billable_periods(chi(2027, 1, 3, 5, 59)), ["2026-11"])
        self.assertEqual(runner.billable_periods(chi(2027, 1, 3, 6, 0)), ["2026-11", "2026-12"])

    def test_nothing_before_start_period(self):
        self.assertEqual(runner.billable_periods(chi(2026, 12, 1, 12)), [])
        self.assertEqual(runner.billable_periods(chi(2026, 12, 12, 12)), ["2026-11"])


@mock.patch("charge.runner.client")
class RunTests(UsageTestBase):
    def test_before_6am_does_nothing(self, m):
        r = runner.run(chi(2026, 12, 12, 5, 30))
        self.assertFalse(UsageInvoice.objects.exists())
        m.create_charge.assert_not_called()
        self.assertTrue(r.skipped)

    def test_backlog_month_is_frozen_and_charged(self, m):
        self.november()
        m.create_charge.return_value = charge_resp("succeeded")
        runner.run(chi(2026, 12, 12, 9))
        inv = UsageInvoice.objects.get(period="2026-11")
        self.assertEqual((inv.billable_loads, inv.rejected_loads, inv.tonu_loads, inv.amount), (4, 2, 1, 30400))
        self.assertEqual(inv.status, UsageInvoice.Status.PAID)
        kw = m.create_charge.call_args.kwargs
        self.assertEqual(m.create_charge.call_args.args, (str(self.company.id),))
        self.assertEqual((kw["amount"], kw["period"], kw["idempotency_key"]), (30400, "2026-11", "spaceline-usage-2026-11-1"))

    def test_snapshot_does_not_move_when_a_load_changes_later(self, m):
        self.november()
        m.create_charge.return_value = charge_resp("succeeded")
        runner.run(chi(2026, 12, 12, 9))
        Load.objects.filter(status=self.st["Delivered"]).update(status=self.st["Rejected"])
        runner.run(chi(2026, 12, 13, 9))
        self.assertEqual(UsageInvoice.objects.get(period="2026-11").billable_loads, 4)

    def test_no_card_waits_without_using_attempts_then_charges_when_card_added(self, m):
        self.november()
        m.create_charge.side_effect = BillingError(422, {"code": "no_card_on_file", "message": "x"})
        runner.run(chi(2026, 12, 12, 9))
        runner.run(chi(2026, 12, 13, 9))
        inv = UsageInvoice.objects.get(period="2026-11")
        self.assertEqual((inv.status, inv.attempts, inv.charge_seq), (UsageInvoice.Status.AWAITING_CARD, 0, 0))

        m.create_charge.side_effect = None
        m.create_charge.return_value = charge_resp("succeeded")
        runner.run(chi(2026, 12, 13, 15))  # same day, card added in between
        inv.refresh_from_db()
        self.assertEqual((inv.status, inv.attempts), (UsageInvoice.Status.PAID, 1))

    def test_declines_retry_once_a_day_and_stop_after_four(self, m):
        self.november()
        m.create_charge.return_value = charge_resp("failed", failure_message="Your card was declined.")
        runner.run(chi(2027, 1, 3, 6))   # creates Nov (backlog) and Dec; both attempted
        UsageInvoice.objects.filter(period="2026-11").update(status=UsageInvoice.Status.PAID)  # focus on December
        m.create_charge.reset_mock()

        dec = UsageInvoice.objects.get(period="2026-12")
        self.assertEqual((dec.status, dec.attempts), (UsageInvoice.Status.DUE, 1))
        runner.run(chi(2027, 1, 3, 7))  # same day: no second attempt
        m.create_charge.assert_not_called()

        for day in (4, 5, 6):
            runner.run(chi(2027, 1, day, 6))
        dec.refresh_from_db()
        self.assertEqual((dec.status, dec.attempts), (UsageInvoice.Status.FAILED, 4))
        keys = [c.kwargs["idempotency_key"] for c in m.create_charge.call_args_list if c.kwargs["period"] == "2026-12"]
        self.assertEqual(keys, ["spaceline-usage-2026-12-2", "spaceline-usage-2026-12-3", "spaceline-usage-2026-12-4"])

        runner.run(chi(2027, 1, 7, 6))  # window over
        self.assertEqual(m.create_charge.call_count, 3)

        runner.reopen("2026-12")
        m.create_charge.return_value = charge_resp("succeeded")
        runner.run(chi(2027, 1, 8, 6))
        dec.refresh_from_db()
        self.assertEqual(dec.status, UsageInvoice.Status.PAID)
        self.assertEqual(m.create_charge.call_args.kwargs["idempotency_key"], "spaceline-usage-2026-12-5")

    def test_billing_outage_is_not_an_attempt_and_reuses_the_key(self, m):
        self.november()
        m.create_charge.side_effect = BillingError(502, "billing service unreachable")
        runner.run(chi(2026, 12, 12, 9))
        inv = UsageInvoice.objects.get(period="2026-11")
        self.assertEqual((inv.status, inv.attempts), (UsageInvoice.Status.DUE, 0))
        m.create_charge.side_effect = None
        m.create_charge.return_value = charge_resp("succeeded")
        runner.run(chi(2026, 12, 12, 10))
        self.assertEqual(m.create_charge.call_args.kwargs["idempotency_key"], "spaceline-usage-2026-11-1")
        inv.refresh_from_db()
        self.assertEqual(inv.status, UsageInvoice.Status.PAID)

    def test_processing_is_reread_not_recharged(self, m):
        self.november()
        m.create_charge.return_value = charge_resp("processing")
        runner.run(chi(2026, 12, 12, 9))
        m.get_charge.return_value = charge_resp("succeeded")
        runner.run(chi(2026, 12, 13, 9))
        m.create_charge.assert_called_once()
        self.assertEqual(UsageInvoice.objects.get(period="2026-11").status, UsageInvoice.Status.PAID)

    def test_preview_changes_nothing(self, m):
        self.november()
        call_command("run_usage_billing", "--preview", "--now", "2026-12-12T09:00:00", stdout=mock.MagicMock())
        self.assertFalse(UsageInvoice.objects.exists())
        m.create_charge.assert_not_called()


@mock.patch("charge.views.timezone.now", return_value=chi(2026, 12, 12, 9))
class UsageApiTests(UsageTestBase):
    def setUp(self):
        super().setUp()
        self.user = CustomUser.objects.create_user(username="u", password="x", first_name="U", last_name="U", is_active=True)
        self.api = APIClient()
        self.api.force_authenticate(self.user)

    def test_months_live_and_frozen(self, _now):
        self.november()
        self.load("Delivered", chi(2026, 12, 2, 12))
        r = self.api.get(reverse("charge-usage"))
        self.assertEqual(r.status_code, 200)
        dec, nov = r.json()["months"]
        self.assertEqual((dec["period"], dec["status"], dec["billable_loads"], dec["amount"]), ("2026-12", "in_progress", 1, 30100))
        self.assertEqual((nov["status"], nov["billable_loads"], nov["rejected_loads"], nov["tonu_loads"], nov["charge_date"]), ("upcoming", 4, 2, 1, "2026-12-03"))
        self.assertEqual(r.json()["pricing"]["base_amount"], 30000)

        with mock.patch("charge.runner.client") as m:
            m.create_charge.return_value = charge_resp("succeeded")
            runner.run(chi(2026, 12, 12, 9))
        nov = self.api.get(reverse("charge-usage")).json()["months"][1]
        self.assertEqual((nov["status"], nov["frozen"]), ("paid", True))

    def test_loads_list_per_group(self, _now):
        self.november(delivered=3, tonu=1, rejected=2)
        url = reverse("charge-usage-loads")
        counts = {g: self.api.get(url, {"period": "2026-11", "group": g}).json()["count"] for g in ["billable", "rejected", "tonu", "all"]}
        self.assertEqual(counts, {"billable": 4, "rejected": 2, "tonu": 1, "all": 6})
        row = self.api.get(url, {"period": "2026-11", "group": "rejected"}).json()["results"][0]
        self.assertEqual(row["status"], "Rejected")

    def test_loads_list_uses_snapshot_once_invoiced(self, _now):
        self.november()
        with mock.patch("charge.runner.client") as m:
            m.create_charge.return_value = charge_resp("succeeded")
            runner.run(chi(2026, 12, 12, 9))
        Load.objects.filter(status=self.st["Delivered"]).update(status=self.st["Rejected"])
        body = self.api.get(reverse("charge-usage-loads"), {"period": "2026-11"}).json()
        self.assertEqual((body["count"], body["frozen"]), (4, True))

    def test_period_out_of_range(self, _now):
        r = self.api.get(reverse("charge-usage-loads"), {"period": "2026-10"})
        self.assertEqual(r.status_code, 400)
