"""Upgrade existing allauth TOTP and recovery records before serving requests."""
from django.db import migrations

from accounts.encryption import MFA_CIPHERTEXT_PREFIX, encrypt_mfa_secret


def _encrypt(value):
    if value.startswith(MFA_CIPHERTEXT_PREFIX):
        return value
    return encrypt_mfa_secret(value)


def encrypt_existing_secrets(apps, schema_editor):
    authenticators = apps.get_model("mfa", "Authenticator").objects.using(schema_editor.connection.alias)
    for authenticator in authenticators.filter(type__in=["totp", "recovery_codes"]):
        data = authenticator.data.copy()
        if "secret" in data:
            data["secret"] = _encrypt(data["secret"])
        if "seed" in data:
            data["seed"] = _encrypt(data["seed"])
        if "migrated_codes" in data:
            data["migrated_codes"] = [_encrypt(code) for code in data["migrated_codes"]]
        if data != authenticator.data:
            authenticator.data = data
            authenticator.save(update_fields=["data"])


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0001_initial"),
        ("mfa", "0003_authenticator_type_uniq"),
    ]

    operations = [migrations.RunPython(encrypt_existing_secrets)]
