"""Form renderer for the S.S.P.R design system.

Django renders each field through `field_template_name`. Pointing it at one project template gives every
form the same field markup (spec 08 §4.5) without editing each form or template. The engine still finds
Django's own form templates, so widgets and error lists render as before.
"""

from django.forms.renderers import DjangoTemplates


class StaffFormRenderer(DjangoTemplates):
    field_template_name = "staff/forms/field.html"
