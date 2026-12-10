# System Admin guide

Sign-in and locking: [for everyone](README.md). You start on **Accounts**. You cannot see patient data.

**New staff member.** **Create account**, enter the name and a unique username, pick one role. The
temporary password is shown **once**: give it to the person directly. It works for one sign-in.

**Someone leaves.** Open the account and select **Disable account**, the same day. Their open session ends
on its next click.

**Locked account.** Filter on **Locked**, open it and select **Unlock account**, after confirming who asked.

**Forgotten password or lost temporary password.** There is no reset page yet (US-05). Disable the account
and create a new one with a new username.

**Security events.** Sign-ins, lockouts and account changes, with patient details hidden.

**Backups.** Each working day run `journalctl --user -u db-lab-2-backup.service -n 20` on the server and
look for failures. Recovery steps are in the [security plan](../security-recovery-plan.md).
