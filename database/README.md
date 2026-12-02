# Database scripts

Written in Sprint 1. Run order (from the Sprint 0 plan):

1. As server admin: `00_server_local.sql` (local only), `01_database.sql`, `02_schemas.sql`, `03_principals.sql`
2. As `deploy`: `python manage.py migrate` (Django tables land in `web`)
3. As `deploy`: `10`–`13` tables, `20` views, `30`–`40` procedures, `50` grants, `60` reference seed
4. `scripts/gen_synthetic.py`, then `61_seed_synthetic.sql`
5. `tests/t10`–`t30`; any failure stops the setup

Rules from the spike:

- Wait with `wait_for_sql` (`scripts/lib.sh`): `master` accepts sign-ins before other databases are open.
- `api` procedures raise if `@@TRANCOUNT > 0`, so a denial audit row can't be rolled back by a caller.
- Django's `accounts` app sets `default_auto_field = AutoField`, so `web.StaffUser.id` is `int`.
