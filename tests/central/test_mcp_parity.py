"""The phase-2 gate test (MCP pivot): every action a page can take has an MCP tool, or is on the explicit web-only list
with its reason, so the tools never drift behind the pages."""
from central import mcp, mcp_parity


def page_actions(app):
    return {r.endpoint for r in app.url_map.iter_rules()
            if 'POST' in r.methods and not r.rule.startswith('/api/') and r.rule != '/mcp'}


def test_every_page_action_has_a_tool_or_is_web_only(app):
    missing = sorted(page_actions(app) - set(mcp_parity.TOOL_FOR) - set(mcp_parity.WEB_ONLY))
    assert not missing, 'add a tool for these page actions, or list them in mcp_parity.WEB_ONLY: %s' % missing


def test_the_lists_name_real_actions_and_tools(app):
    actions = page_actions(app)
    assert not set(mcp_parity.TOOL_FOR) & set(mcp_parity.WEB_ONLY)
    assert set(mcp_parity.TOOL_FOR) <= actions and set(mcp_parity.WEB_ONLY) <= actions
    assert all(tool in mcp.TOOLS for tool in mcp_parity.TOOL_FOR.values())
    assert all(reason.strip() for reason in mcp_parity.WEB_ONLY.values())


def test_page_writes_have_write_tools():
    assert all(mcp.TOOLS[tool]['level'] == 'write' for tool in mcp_parity.TOOL_FOR.values())


def test_tools_that_cannot_be_undone_need_confirmation():
    for word in ('remove', 'disable', 'revoke', 'close', 'reject'):
        for name, spec in mcp.TOOLS.items():
            if name.startswith(word) or ('_' + word) in name:
                assert name in mcp.DESTRUCTIVE, name
    assert mcp.DESTRUCTIVE['decide_plan']({'decision': 'reject'}) and not mcp.DESTRUCTIVE['decide_plan']({'decision': 'approve'})
