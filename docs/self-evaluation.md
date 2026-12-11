# Lab self-evaluation

Draft for Kayden to rewrite in his own words. Dec 9, 2026.

| Checklist item | Where it stands | Evidence |
|---|---|---|
| Approval from Prof. Enke | Requirements approval recorded (Dec 6). Demonstration and final approval pending | [amendments](amendments-worklist.md) |
| Needs assessment | Version 1: focuses on controls that small practices switch off or never check | Project documents |
| Works | Automated checks pass. **Hand acceptance by role is not finished** | [test log](test-log.md) |
| Meets client needs | All 30 stories have pages or scripts. US-05 (password reset) and US-20 (break-glass page) were added after the Dec 9 review | [gaps](#gaps) |
| User experience | Every staff page uses the shared S.S.P.R layout (merged Dec 11). Timed walkthroughs (NFR-15) not done | [workflows](workflows-ui.md), [walkthrough](walkthrough.md) |
| Secure coding | Role checks in views and database grants, parameterized procedures, MFA, lockout, idle lock, append-only audit | [security plan](security-recovery-plan.md) |
| User interface | Server-rendered forms in a shared design system, reviewed against WCAG 2.2 AA | [brand pages](brand-pages.md), [session lock](session-lock.md) |
| Ready for deployment | Deployed to Azure on the free tier (Dec 11); also runs locally from scripts | [Azure deployment](azure-deployment.md) |
| Security and recovery plan | Written; encrypted scheduled backups and a restore script | [plan](security-recovery-plan.md) |

## Gaps

| Gap | Effect | What would close it |
|---|---|---|
| Backups, certificate and `.env` on one computer | Losing the machine loses everything | Off-site copy. Accepted as a known limit for this lab (Kayden, Dec 11) |
| TDE built but not yet turned on for `db_lab2` (NFR-08) | A copied volume is readable until it is | Run `scripts/enable_tde.sh` twice, copying the key off the computer between runs |
| Local web traffic over HTTP (NFR-09) | Acceptable only on loopback; SQL Server already forces TLS | HTTPS when deployed |
| No button to mark a visit roomed or in progress | Today shows "Checked in" until signing | A status control on the chart |
| Backup failures raise no alert | Could go unnoticed | Notification on failure |

## What I would do differently

_Kayden to write. One real example: every automated form test passed while every form failed in a browser,
because the test client sends no `Origin` header. Check one real browser early._

## Peer evaluations

No peer evaluations were received for this lab, so there are no responses to record.
