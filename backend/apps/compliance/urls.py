from django.urls import path

from apps.compliance import ops

app_name = "ops"
urlpatterns = [
    path("", ops.home, name="home"),
    path("kyc", ops.kyc, name="kyc"),
    path("business", ops.business, name="business"),
    path("cases", ops.cases, name="cases"),
    path("adjustments", ops.adjustments, name="adjustments"),
    path("disputes", ops.disputes, name="disputes"),
    path("bills", ops.bill_payments, name="bills"),
    path("outside", ops.outside_payments, name="outside"),
    path("ledger", ops.ledger_view, name="ledger"),
    path("agents", ops.agents, name="agents"),
    path("users", ops.users, name="users"),
    path("users/<uuid:user_id>", ops.user_detail, name="user"),
    path("merchants", ops.merchants, name="merchants"),
    path("audit", ops.audit_log, name="audit"),
]
