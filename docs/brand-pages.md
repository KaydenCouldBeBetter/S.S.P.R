# Sign-in and account setup pages (spec 08 §3.7)

Sign-in, the authenticator code, authenticator setup, "Confirm it's you", recovery codes and the forced
password change all use one brand-only layout: the white bar with just the brand and Help, then one
centred 440 px card. The card has a heading with an icon, one sentence saying what to do, the fields, the
primary action on the left and a quiet action (Get help, Cancel, Sign out) on the right or below.

## How it works

- `allauth/layouts/base.html` asks `request|is_brand_page` (in `patients/templatetags/sspr_ui.py`). It is true
  when nobody is signed in, when the account must change its password, or when the page is one of the
  sign-in steps (`account_login`, `mfa_authenticate`, `mfa_activate_totp`, the recovery-code pages and the
  two "Confirm it's you" pages). Then the app bar shows only the brand, and `<main>` itself becomes the card,
  so allauth's own pages fit without extra wrappers.
- The pages above are overridden with plain HTML so every field has a visible label (allauth's defaults
  hid the labels on the code and re-authentication forms) and the copy is the practice's own.
- No behaviour changed: the same allauth views, forms, field names, audit hooks and redirects. The
  authenticator QR code now has a descriptive alt text instead of the secret itself; the secret is in the
  labelled "Setup key" field.
- "Your account" (password, two-factor and the keyboard shortcut) keeps the normal app bar.

## One question Prof. Enke might ask

*Why does the code page not show the app's navigation?* Until the second factor is checked the person is
not signed in, so there is nothing they may open yet. Showing navigation would invite clicks that only
bounce back to sign-in.
