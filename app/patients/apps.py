from django.apps import AppConfig


class PatientsConfig(AppConfig):
    name = "patients"

    def ready(self):
        # Connect the sign-out hook that ends a user's emergency access (clinical.break_glass_hold).
        from clinical import break_glass_hold  # noqa: F401
