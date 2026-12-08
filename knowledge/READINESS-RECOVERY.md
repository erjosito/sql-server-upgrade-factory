# Instance readiness and recovery

Knowledge ID: READINESS-RECOVERY
Reviewed: 2026-12-08
Scope: standalone SQL Server Database Engine upgrade planning. AG, FCI, replication and other components require additional plans.

## Guidance

- Inventory the instance, not only its user databases: installed components, instance identity, edition, collation, service identities, logins and SIDs, server roles, Agent jobs, linked servers, credentials, endpoints, encryption dependencies and configuration.
- Discover connecting applications and client/provider dependencies. Inventory and transient session observations do not prove complete application coverage or business ownership.
- Review release notes, discontinued functionality, third-party support and target-specific hardware/OS requirements. Keep the approved target build and update policy explicit.
- Define the outage, stop/go authority, acceptance criteria, application owner involvement and a recovery plan before execution.
- Back up databases and the objects and key material required for recovery. Include relevant system databases and encryption certificates/keys. Validate recoverability, not just the presence of a backup file.
- Run integrity checks before the change. Establish application and workload baselines where application acceptance or performance claims will be made.
- Capture relevant instance configuration so that preservation can be checked after Setup.
- SQL Server Setup must run with the required Windows and SQL permissions. The expert must report insufficient permissions, never invent an elevation or reset procedure.
- Native Setup rules remain authoritative. Custom factory checks are not equivalent to SSMS Upgrade Assessment or a complete native compatibility assessment.
- An in-place upgrade overwrites the previous engine. Do not promise an in-place downgrade or a restore of newer-format databases to an older engine.
- Use an approved backup-and-restore runbook for on-premises fallback. Do not make Azure disk snapshots or VM disk swaps a customer recovery prerequisite.
- Do not import generic documentation's tool recommendations without checking support for the exact versions involved.

## Backup-based fallback

- Retain pre-upgrade full backups and the applicable differential/log chain in an approved location independent of the source machine. Record the recovery point, retention, access, capacity, recovery-time estimate and person authorized to invoke the plan.
- Recover onto a compatible original-version instance, rebuilding or provisioning it when necessary. Follow the documented source version/build requirements for system-database recovery; alternatively recreate instance objects from reviewed scripts. A SQL 2022 backup cannot be restored to SQL 2019, even if database compatibility level was preserved.
- Include logins and SIDs, Agent jobs, configuration, encryption certificates/private keys and protected key passwords as applicable. A database backup alone is not evidence that the whole instance can be recovered.
- `RESTORE VERIFYONLY` and backup checksums are evidence about the backup, not a successful test restore. Record an actual restore rehearsal, integrity checks, application reconnection and owner acceptance separately. Missing off-machine copies, fallback capacity or restore testing must remain explicit gaps.
- Define how writes accepted after the pre-upgrade recovery point will be handled. Never imply that a backup-based fallback automatically preserves post-upgrade transactions.

The current executable pilot has an internal, disposable-Azure-lab checkpoint safeguard. That lab mechanism is not the on-premises recovery design and is not an implemented database-restore workflow. Retain its historical audit without presenting snapshot readiness as production recoverability.

## Evidence needed

Instance inventory; integrity results; verified recovery evidence; dependency and owner coverage; approved outage; media provenance; prerequisites; topology-specific plan; required execution permissions.

## TDE recovery-material gate

TDE is supported by SQL Server 2022. Enabling TDE is not itself a native Setup incompatibility.

Microsoft instructs administrators to back up the TDE certificate and its private key immediately after enabling encryption. A database restore or attach on another server requires the matching certificate and private key; a public certificate alone is insufficient.

The factory's `tde-certificate-recoverability` check is an explicit recoverability policy. For certificate-protected user databases it requires a matching certificate and a non-null `sys.certificates.pvt_key_last_backup_date`. A null date means no recorded private-key export. Do not ignore a remaining database encryption key just because encryption has been turned off: protected log records and backups can still require the certificate.

Remediation: export the exact protecting certificate WITH PRIVATE KEY into an approved protected backup location, retain the password securely, and rerun assessment. SQL Server 2019 supports CER/PVK export; do not recommend SQL 2022-only direct PFX syntax to a SQL 2019 source.

A non-null export date proves only that an export was recorded. It does not prove that the files still exist, that the password is retained, that recovery material is stored off-machine or that a restore has been tested. Asymmetric/EKM protectors require separate reviewed recovery evidence; a certificate-export date cannot establish their recoverability.

The lab's intentionally unexported certificate is a synthetic factory-policy block, not evidence that native Setup would reject TDE. Never delete certificates or master keys merely to clear the gate; historical encrypted backups may depend on them.

## Sources

- [Microsoft: plan and test the Database Engine upgrade](https://learn.microsoft.com/en-us/sql/database-engine/install-windows/plan-and-test-the-database-engine-upgrade-plan?view=sql-server-ver16)
- [Microsoft: upgrading using SQL Server Setup](https://learn.microsoft.com/en-us/sql/database-engine/install-windows/upgrade-sql-server-using-the-installation-wizard-setup?view=sql-server-ver16)
- [Microsoft: transparent data encryption and certificate recovery requirements](https://learn.microsoft.com/en-us/sql/relational-databases/security/encryption/transparent-data-encryption?view=sql-server-ver16)
- [Microsoft: sys.certificates and private-key export metadata](https://learn.microsoft.com/en-us/sql/relational-databases/system-catalog-views/sys-certificates-transact-sql?view=sql-server-ver15)
- [Microsoft: BACKUP CERTIFICATE, including SQL 2019 private-key export](https://learn.microsoft.com/en-us/sql/t-sql/statements/backup-certificate-transact-sql?view=sql-server-ver15)

This summary is intentionally conservative. Missing evidence is an unknown or a failed gate, not evidence of readiness.
