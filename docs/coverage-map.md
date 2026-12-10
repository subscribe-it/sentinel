# Coverage map

What Sentinel detects, mapped to OWASP Top 10 categories and MITRE ATT&CK techniques.
Detection = deterministic tool; the agent explains and correlates.

| Threat | OWASP category | MITRE ATT&CK | Detection (tool) | Agent | Edition |
|---|---|---|---|---|---|
| Outdated platform / plugin / dependency with known CVE | Vulnerable and outdated components; supply chain | T1190 Exploit Public-Facing Application | inventory vs vulnerability DB | platform auditor | v2 (closed) |
| Exposed `.env`, `.git`, backups, debug logs | Security misconfiguration | T1552.001 Credentials in Files | passive scan (exposure) | external auditor | v1 (open) |
| Missing security headers, weak TLS, version leaks | Security misconfiguration; cryptographic failures | - | passive scan (headers, TLS) | external auditor | v1 (open) |
| User enumeration (WP REST), open xmlrpc | Identification and authentication failures | T1589 Gather Victim Identity Information | passive scan (wordpress) | external auditor | v1 (open) |
| Brute force on login | Identification and authentication failures | T1110 Brute Force | logs / CrowdSec | log analyst | v2 (closed) |
| New unknown admin account | Identification and authentication failures | T1136 Create Account | connector inventory diff | platform auditor | v2 (closed) |
| Modified core/plugin files | Software and data integrity failures | T1505.003 Web Shell | checksums vs official release | platform auditor | v2 (closed) |
| Skimmer / new script on checkout (Magecart) | Software and data integrity failures | T1059.007 JavaScript; T1185 Browser Session Hijacking | checkout baseline diff, CSP reports | checkout guard | baseline v1, alerts v2 |
| Site down, slow, expired cert or domain | - (availability) | T1498/T1499 Network / Endpoint DoS | uptime (2 probes), TLS, RDAP | reporter | v1 (open) |
| DNS changes, blacklisting | - | T1584.002 DNS Server | DNS diff, Safe Browsing | reporter | v2 (closed) |
| No working backup (ransomware impact) | - | T1486 Data Encrypted for Impact | backup presence + test restore | reporter | v3 (closed) |
| Nobody notices the attack | Security logging and alerting failures | - | the whole harness | all | - |

Not covered: real-time blocking (WAF / CrowdSec bouncers do that), zero-days, malware
removal, source-code review of custom applications.
