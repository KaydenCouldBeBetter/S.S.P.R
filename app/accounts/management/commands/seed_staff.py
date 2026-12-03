"""Create the synthetic Hollow Pine staff accounts that seed data and tests refer to.

Every account gets an unusable password, so nobody can sign in with it and no password is stored
in the code. Safe to run again: existing accounts are left unchanged.
"""
from django.core.management.base import BaseCommand
from django.utils import timezone

from accounts.models import Role, StaffUser

# username, first name, last name, role, credentials, active
STAFF = [
    ("mwhitcomb", "Maren", "Whitcomb", Role.PROVIDER, "MD", True),
    ("dokafor", "Daniel", "Okafor", Role.PROVIDER, "DO", True),
    ("pnair", "Priya", "Nair", Role.PROVIDER, "NP", True),
    ("jbeck", "Jolene", "Beck", Role.NURSE, "RN", True),
    ("tsalas", "Teo", "Salas", Role.MEDICAL_ASSISTANT, "CMA", True),
    ("kbrandt", "Kira", "Brandt", Role.MEDICAL_ASSISTANT, "CMA", True),
    ("alund", "Avery", "Lund", Role.MEDICAL_ASSISTANT, "CMA", True),
    ("rfontaine", "Rosa", "Fontaine", Role.FRONT_DESK, None, True),
    ("ghale", "Gordon", "Hale", Role.FRONT_DESK, None, True),
    ("sivers", "Sam", "Ivers", Role.BILLING, None, True),
    ("lmercer", "Lena", "Mercer", Role.PRACTICE_MANAGER, None, True),
    ("itcontract", "Noor", "Haddad", Role.SYSTEM_ADMIN, None, True),
    # A departed employee, for the disabled-account tests (US-02).
    ("cdoyle", "Casey", "Doyle", Role.MEDICAL_ASSISTANT, "CMA", False),
]


class Command(BaseCommand):
    help = "Create synthetic staff accounts with unusable passwords."

    def add_arguments(self, parser):
        parser.add_argument("--database", default="deploy")

    def handle(self, *args, **options):
        alias = options["database"]
        users = StaffUser.objects.db_manager(alias)
        created = 0
        for username, first, last, role, credentials, active in STAFF:
            if users.filter(username=username).exists():
                continue
            users.create_user(
                username, None, role_code=role, first_name=first, last_name=last,
                credentials=credentials, is_active=active,
                disabled_at=None if active else timezone.now(),
            )
            created += 1
        self.stdout.write(f"seed_staff: {created} created, {len(STAFF) - created} already present")
