from sentinel_mcp_scan.server import UNTRUSTED_NOTE, server, untrusted

EXPECTED = {"get_report", "diff_reports", "uptime_summary", "list_incidents"}


async def test_only_read_only_tools_are_exposed() -> None:
    tools = await server.list_tools()
    assert {t.name for t in tools} == EXPECTED


def test_untrusted_wrapper() -> None:
    assert untrusted({"x": 1}) == {"note": UNTRUSTED_NOTE, "data": {"x": 1}}
