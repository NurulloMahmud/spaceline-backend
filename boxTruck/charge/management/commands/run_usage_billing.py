"""Freeze closed months into usage invoices and charge them through the billing service.

Run it hourly from cron; it decides by itself what is due (see charge.runner):

    0 * * * *  cd /home/api/spaceline/boxTruck && ../venv/bin/python manage.py run_usage_billing

    manage.py run_usage_billing --preview          counts and amounts per month, changes nothing
    manage.py run_usage_billing --no-charge        only create the invoices, send nothing
    manage.py run_usage_billing --retry 2026-11    give a failed month a fresh set of attempts
"""
from datetime import datetime

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from charge import runner
from charge.models import UsageInvoice
from charge.usage import charge_date, count_usage, period_of, periods_between, tz


class Command(BaseCommand):
    help = "Usage billing: invoice closed months ($base + $ per load) and charge them."

    def add_arguments(self, parser):
        parser.add_argument("--preview", action="store_true", help="print what each month comes to; change nothing")
        parser.add_argument("--no-charge", action="store_true", help="create invoices but send nothing to billing")
        parser.add_argument("--retry", metavar="YYYY-MM", help="reopen a failed month for a fresh set of attempts")
        parser.add_argument("--now", help="pretend it is this time (ISO, billing timezone if naive); for testing")

    def handle(self, *args, **opts):
        now = self._now(opts.get("now"))

        if opts.get("retry"):
            try:
                inv = runner.reopen(opts["retry"])
            except UsageInvoice.DoesNotExist:
                raise CommandError(f"no invoice for {opts['retry']}")
            except ValueError as exc:
                raise CommandError(str(exc))
            self.stdout.write(f"{inv.period} reopened; it is charged on the next run")
            return

        if opts.get("preview"):
            self._preview(now)
            return

        report = runner.run(now, charge=not opts.get("no_charge"))
        lines = list(report.lines())
        for line in lines or ["nothing to do"]:
            self.stdout.write(line)

    def _now(self, raw):
        if not raw:
            return timezone.now()
        dt = datetime.fromisoformat(raw)
        return dt if dt.tzinfo else dt.replace(tzinfo=tz())

    def _preview(self, now):
        invoices = {i.period: i for i in UsageInvoice.objects.all()}
        for p in periods_between(settings.USAGE_BILLING_START_PERIOD, period_of(now)):
            inv = invoices.get(p)
            if inv:
                self.stdout.write(
                    f"{p}  {inv.billable_loads:4d} loads  (rejected {inv.rejected_loads}, tonu {inv.tonu_loads})"
                    f"  ${inv.amount / 100:,.2f}  {inv.status}, {inv.attempts} attempt(s)"
                )
            else:
                u = count_usage(p)
                self.stdout.write(
                    f"{p}  {u.billable:4d} loads  (rejected {u.rejected}, tonu {u.tonu})"
                    f"  ${u.amount / 100:,.2f}  not invoiced yet, charged from {charge_date(p)}"
                )
