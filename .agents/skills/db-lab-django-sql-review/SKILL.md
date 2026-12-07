---
name: db-lab-django-sql-review
description: Implement or review DB Lab 2's Django-to-SQL Server boundary when a change touches clinical views, stored procedure calls, result sets, role aliases, authentication, or audit integration.
---

# Review DB Lab 2's Django-to-SQL boundary

Read the repository agent rules, the story and role matrix if available, and the actual Django caller, T-SQL procedure, grants, and tests at the target ref. Record the expected roles, procedure parameters, result sets and order, denials, and audit effects before changing the contract.

- Derive the actor and connection alias from the authenticated, active staff account and server-side role mapping. Keep deployment credentials out of request-serving configuration. Verify the database-side role check and grants against the intended caller.
- Bind procedure arguments with driver parameters and select procedure names from known application code. Account for transaction settings, including project settings or call sites that could put the procedure inside an outer Django transaction.
- Consume every result set and surface late errors before treating the call as successful. Verify the actual driver behavior for empty sets, multiple sets, and output parameters where used. Preserve error mappings such as denied access and stale writes without exposing raw database errors or patient data.
- Trace the successful operation and denial through their expected audit records. Check that audited reads are committed before results are returned, and keep patient data and search terms out of application logs and URLs.
- Use the repository's SQL and Django test commands for integrated evidence. For a changed web flow, exercise the intended user role and a denied role through the normal entry point, using synthetic records. Check session and MFA behavior when affected.

Report findings with file locations and the relevant story or contract. Record which checks ran and which require the target driver, a database, or manual UI acceptance.
