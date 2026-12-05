# DB Lab 2 agent workflow

Read [the project workflow](.claude/rules/agent-workflow.md) and [Git rules](.claude/rules/committing.md) before working. These rules apply across agents.

1. Identify the active branch and compare it with the relevant local and remote-tracking refs. Read the local requirements, design and status log when available. If they are missing, record the gap and use the checked-in ADR, README and test log on the relevant ref as evidence. Keep requirements approval and manual acceptance separate from implementation and test results.
2. Work one story or database contract at a time. Record the story, user roles, procedure and result-set contract, expected denials and audit behavior, and acceptance checks before coding. Keep changes in the story branch and follow the Git rules for commits and pushes.
3. Use one implementation agent to own the changes and the evidence. For consequential permission, audit, authentication or migration diffs, request an independent read-only review when delegation is authorized. Give the reviewer the immutable diff or commit range, expected behavior and tests already run. Resolve findings and rerun affected checks before handoff.
4. Validate the changed layer first. On the supported Fedora/Podman environment, run the Sprint 1 disposable database suites for changes that touch SQL or its Django contract. Add a manual role-based UI check for application stories. Record the ref, environment, command and result, and mark checks that still need to run.
5. Update the local status log when available. Include the decision, owner, evidence and next step. Use the existing Sprint 0 Definition of Done when available and record human acceptance separately.

## Skills by task

- Start or resume with the local status log and repository refs. Use catch-up when explicitly requested.
- Use the SQL and Django verification commands in the relevant branch's database README. Use the Codex Security patch-risk skill for impact review of an immutable patch when applicable.
- Use the Figma diagram skill for requested FigJam diagrams and the documents or PDF skill for the corresponding submission format.
- Use file-pr and babysit-pr when those actions are requested. For manual acceptance, give Kayden the exact role, flow and expected result.
