# Lab self-evaluation

Draft for Kayden to rewrite in his own words. Dec 9, 2026.

| Checklist item | Where it stands | Evidence |
|---|---|---|
| Approval from Prof. Enke | Requirements approval recorded (Dec 6). Demonstration and final approval pending | [amendments](amendments-worklist.md) |
| Needs assessment | Version 1: focuses on controls that small practices switch off or never check | Project documents |
| Works | Automated checks pass. **Hand acceptance by role is not finished** | [test log](test-log.md) |
| Meets client needs | 28 of 30 stories have pages or scripts. US-05 (password reset) and US-20 (break-glass screen) do not | [gaps](#gaps) |
| User experience | Shared layout on staff pages. Timed walkthroughs (NFR-15) not done. The chart, reports and vitals pages still use their own headers | |
| Secure coding | Role checks in views and database grants, parameterized procedures, MFA, lockout, idle lock, append-only audit | [security plan](security-recovery-plan.md) |
| User interface | Server-rendered, plain forms | |
| Ready for deployment | Runs locally from scripts. **Not deployed to Azure** | [README](../README.md) |
| Security and recovery plan | Written; encrypted scheduled backups and a restore script | [plan](security-recovery-plan.md) |

## Gaps

| Gap | Effect | What would close it |
|---|---|---|
| Backups, certificate and `.env` on one computer | Losing the machine loses everything | Off-site copy |
| Database files not encrypted at rest (NFR-08) | A copied volume is readable | Turn on transparent data encryption |
| Local traffic over HTTP; SQL Server accepts unencrypted connections (NFR-09) | Acceptable only on loopback | HTTPS when deployed; force encryption |
| US-05 password reset | A forgotten password means a new account | Admin-issued temporary password |
| US-20 break-glass screen | Emergency access is a manual procedure | A page over the existing procedures |
| No button to mark a visit roomed or in progress | Today shows "Checked in" until signing | A status control on the chart |
| Backup failures raise no alert | Could go unnoticed | Notification on failure |

## What I would do differently

_Kayden to write. One real example: every automated form test passed while every form failed in a browser,
because the test client sends no `Origin` header. Check one real browser early._

## Peer evaluations

| Date | Reviewer | Comment | My response and action |
|---|---|---|---|
| | | | |
