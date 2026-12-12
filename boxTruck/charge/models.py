from django.db import models


class UsageInvoice(models.Model):
    """One closed month's usage bill, frozen when it is first billed.

    The counts and the load ids behind them are a snapshot: a load rejected or deleted after
    the snapshot does not change a bill that was already worked out. The money itself lives in
    the billing service; ``billing_charge_id`` points at the latest attempt there.
    """

    class Status(models.TextChoices):
        DUE = "due", "Due"                          # next attempt on the next run (retries too)
        AWAITING_CARD = "awaiting_card", "Awaiting card"  # no card on file; charged once one is
        PROCESSING = "processing", "Processing"      # billing accepted it, Stripe not final yet
        PAID = "paid", "Paid"
        FAILED = "failed", "Failed"                  # every attempt in the window was declined

    period = models.CharField(max_length=7, unique=True)  # "YYYY-MM"
    total_loads = models.PositiveIntegerField(default=0)
    billable_loads = models.PositiveIntegerField(default=0)
    rejected_loads = models.PositiveIntegerField(default=0)
    tonu_loads = models.PositiveIntegerField(default=0)
    load_ids = models.JSONField(default=dict)  # {"billable": [...], "rejected": [...], "tonu": [...]}

    base_amount = models.PositiveIntegerField()      # cents
    per_load_amount = models.PositiveIntegerField()  # cents
    amount = models.PositiveIntegerField()           # cents
    currency = models.CharField(max_length=3, default="usd")

    status = models.CharField(max_length=20, choices=Status.choices, default=Status.DUE)
    attempts = models.PositiveSmallIntegerField(default=0)   # card attempts in the current window
    charge_seq = models.PositiveIntegerField(default=0)      # never resets: keeps billing keys unique
    last_attempt_on = models.DateField(null=True, blank=True)  # billing-timezone day
    last_attempt_at = models.DateTimeField(null=True, blank=True)
    last_error = models.TextField(blank=True, default="")
    billing_charge_id = models.CharField(max_length=64, blank=True, default="")
    paid_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "charge_usage_invoices"
        ordering = ["-period"]

    def __str__(self):
        return f"{self.period} {self.amount / 100:.2f} {self.currency} ({self.status})"

    @property
    def idempotency_key(self):
        """Key for the *next* attempt. A retry is a new charge in billing, so each needs its own."""
        return f"spaceline-usage-{self.period}-{self.charge_seq + 1}"
