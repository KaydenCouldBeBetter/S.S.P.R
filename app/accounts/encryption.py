"""Authenticated encryption for factors and short-lived session data."""
from base64 import urlsafe_b64encode

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from django.conf import settings
from django.contrib.sessions.serializers import JSONSerializer
from django.utils.crypto import salted_hmac

MFA_CIPHERTEXT_PREFIX = "fernet:v1:"


def _cipher(purpose):
    # Distinct keys for session data and MFA records, derived from the environment's secret.
    return MultiFernet([
        Fernet(urlsafe_b64encode(salted_hmac(
            f"db-lab2.{purpose}.v1", "", secret=key, algorithm="sha256"
        ).digest()))
        for key in (settings.SECRET_KEY, *settings.SECRET_KEY_FALLBACKS)
    ])


def encrypt_mfa_secret(secret):
    return MFA_CIPHERTEXT_PREFIX + _cipher("mfa").encrypt(secret.encode()).decode("ascii")


def decrypt_mfa_secret(value):
    if not value.startswith(MFA_CIPHERTEXT_PREFIX):
        raise InvalidToken
    return _cipher("mfa").decrypt(value.removeprefix(MFA_CIPHERTEXT_PREFIX).encode()).decode()


class EncryptedSessionSerializer(JSONSerializer):
    """Protect the temporary TOTP setup secret that allauth puts in the session."""

    def dumps(self, value):
        return _cipher("session").encrypt(super().dumps(value))

    def loads(self, value):
        return super().loads(_cipher("session").decrypt(value))
