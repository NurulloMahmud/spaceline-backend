from django.contrib import admin

from .models import UsageInvoice


@admin.register(UsageInvoice)
class UsageInvoiceAdmin(admin.ModelAdmin):
    list_display = ("period", "billable_loads", "rejected_loads", "tonu_loads", "amount", "status", "attempts", "last_attempt_at", "paid_at")
    list_filter = ("status",)
    readonly_fields = [f.name for f in UsageInvoice._meta.fields]

    def has_add_permission(self, request):
        return False
