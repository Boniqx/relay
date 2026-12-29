# Hosting Relay for a private portfolio demo

**Budget about $13 per month** for a small, always-on demo in US East (N. Virginia). This is a proposed design for synthetic data. No AWS account was accessed, no resources were created and no cloud tests were run.

## One host, one database

```text
Allowlisted reviewers
         │ HTTPS 443
         ▼
┌─ Lightsail Linux instance ──────────────────────────────┐
│ TLS reverse proxy                                       │
│        │ loopback                                       │
│        ▼                                                │
│ FastAPI + static UI ──► SQLite on local SSD             │
│        │                   │ jobs, stock, runs, trace   │
│        └─► local Redis     ▼                            │
│            coordination    nightly SQLite backup        │
└──────────────────────────────────────┬──────────────────┘
                                       ▼
                            Daily Lightsail snapshots
```

Run the proxy, app and Redis as separately supervised, unprivileged services. Keep one app process and a local database file. This avoids network storage and keeps coordination close to the data. Use the deterministic planner. The sizing assumes at most five simultaneous reviewers, light writes, under 1 GB of application data and under 10 GB total monthly network traffic. Validate memory during concurrent password checks before inviting reviewers.

## Monthly estimate

Public list prices checked 26 December 2026, in USD, before tax and without credits. [AWS Lightsail pricing](https://aws.amazon.com/lightsail/pricing/).

| Item | Assumption | Monthly cost |
| --- | --- | ---: |
| Linux general purpose bundle with public IPv4 | One full month, 2 vCPUs, 2 GB RAM, 60 GB SSD and 3 TB transfer allowance | $12.00 |
| Instance snapshots | 20 GB-month total billable storage across retained snapshots × $0.05 | $1.00 |
| **Estimated total** | | **$13.00** |

Snapshot usage depends on the actual retained data. At 60 billable GB-months the estimate rises to **$15.00**. Allow for an existing domain, DNS provider and no-cost TLS certificate. The estimate excludes domain registration, overages, paid monitoring, managed databases, model inference, additional backup copies, restore hosts and operator time. Recheck prices before provisioning.

## Conditions for a hosted demo

1. **Limit exposure.** Restrict HTTPS to reviewer IPs and key-only SSH to administrator IPs. Remove broad default rules on both address families. Apply a host firewall too, since the Lightsail public firewall leaves private traffic and outbound requests outside its scope. [AWS firewall guide](https://docs.aws.amazon.com/lightsail/latest/userguide/understanding-firewall-and-port-mappings-in-amazon-lightsail.html).
2. **Set an explicit origin.** Configure the hosted hostname and HTTPS origin in Relay and the proxy. Trust forwarded headers only from that proxy. Verify CSRF rejection, session expiry, logout and secure, HTTP-only, same-site cookies through the actual proxy. Remove local demo shortcuts and use individual, time-limited reviewer access. [OWASP session guidance](https://cheatsheetseries.owasp.org/cheatsheets/Session_Management_Cheat_Sheet.html).
3. **Isolate state.** Give only the app and backup process access to SQLite. Keep the database and backups outside the web root. Restrict Redis to a local socket or loopback, limit its memory, disable eviction of coordination keys and allow only required commands. Block access to Redis and the app port from the network. [Redis security guidance](https://redis.io/docs/latest/operate/oss_and_stack/management/security/).
4. **Operate and recover.** Monitor disk space, memory, failed logins, failed runs, backup age and certificate expiry. Redact request bodies, cookies and tokens from logs. Patch on a schedule. Take a consistent nightly database copy with the [SQLite backup API](https://www.sqlite.org/backup.html) before the snapshot window. Lightsail retains the latest seven automatic snapshots and deletes them with the instance. Keep a manual copy before replacing it. [AWS snapshot retention](https://docs.aws.amazon.com/lightsail/latest/userguide/amazon-lightsail-keeping-automatic-snapshots.html).

## Recovery drill and remaining gaps

Restore a snapshot to an isolated instance with traffic blocked. Check database integrity, invalidate restored sessions and start with empty Redis state. Compare job and inventory records with the last committed approvals. Flag interrupted runs for review and require fresh approval for uncertain changes. Verify read access, ownership checks and a synthetic approval before restoring traffic. Daily backups target at most 24 hours of lost work if the latest copy is valid. Recovery time is unmeasured.

The host is a single failure domain. A machine administrator can alter both records and their audit trail. This estimate buys no automatic failover or independently protected audit log. Before real customer use, require a separate security review, MFA and access revocation, encryption and key management checks, off-host tamper-resistant logs, retention rules, isolated backups and demonstrated restores. If concurrent writes or availability become limiting, price and test a migration to managed PostgreSQL and private managed Redis-compatible storage before adding app replicas.
