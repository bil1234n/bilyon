"""Sent inside the settling transaction, so receivers' writes commit or roll back with the payment."""
from django.dispatch import Signal

payment_succeeded = Signal()  # kwargs: payment
payment_failed = Signal()     # kwargs: payment (declined / cancelled / expired)
