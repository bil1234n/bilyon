"""What a phone sends when it joins an account (shared by the phone + PIN and the passkey endpoints)."""
from __future__ import annotations

from rest_framework import serializers

from apps.accounts import phone
from apps.accounts.models import TrustedDevice


class DeviceFields(serializers.Serializer):
    device_id = serializers.CharField(max_length=64)
    device_key = serializers.CharField(max_length=128, help_text="base64url P-256 point made in the security chip")
    device_proof = serializers.CharField(max_length=128, help_text="Signature over the enrolment text (deviceproof)")
    device_name = serializers.CharField(max_length=80, required=False, allow_blank=True, default="Phone")
    platform = serializers.CharField(max_length=16, required=False, allow_blank=True, default="")
    key_level = serializers.ChoiceField(choices=TrustedDevice.KeyLevel.choices, required=False,
                                        default=TrustedDevice.KeyLevel.SOFTWARE)
    signals = serializers.DictField(required=False, default=dict)


def to_info(d: dict) -> phone.DeviceInfo:
    return phone.DeviceInfo(device_id=d["device_id"], key=d["device_key"], proof=d["device_proof"],
                            name=d["device_name"], platform=d["platform"], level=d["key_level"], signals=d["signals"])
