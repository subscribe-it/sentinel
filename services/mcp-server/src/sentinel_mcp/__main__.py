"""MCP server exposing READ-ONLY tools: list_sites, get_scan_report, list_incidents, uptime_summary.

Rules: no tool executes commands or changes state; log-derived text is passed as
untrusted data (prompt-injection defence); every call goes through Keycloak auth and audit log.
"""
