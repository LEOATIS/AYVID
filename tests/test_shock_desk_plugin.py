"""Shock Desk plugin: manifests parse and every reference points at something real."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "integrations" / "claude-plugin" / "shock-desk"
SERVER_TOOLS = {"trace_exposure", "get_metric", "find_analog_shocks"}


def _frontmatter(path: Path) -> dict[str, str]:
    text = path.read_text()
    match = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    assert match, f"{path.name} has no frontmatter"
    return dict(line.split(":", 1) for line in match.group(1).splitlines() if ":" in line)


def test_manifest_parses_and_declares_config_used_by_mcp_json():
    manifest = json.loads((PLUGIN / ".claude-plugin" / "plugin.json").read_text())
    assert re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", manifest["name"])
    assert manifest["version"] and manifest["description"] and manifest["author"]["name"]
    assert manifest["userConfig"]["ayvid_mcp_token"]["sensitive"] is True

    mcp = json.loads((PLUGIN / ".mcp.json").read_text())
    server = mcp["mcpServers"]["ayvid"]
    assert server["type"] == "http"
    refs = set(re.findall(r"\$\{user_config\.(\w+)\}", json.dumps(mcp)))
    assert refs and refs <= set(manifest["userConfig"])
    assert "Bearer " in server["headers"]["Authorization"]  # value is a template, not a secret
    assert not re.search(r"Bearer [A-Za-z0-9]{16,}", json.dumps(mcp))


@pytest.mark.parametrize("name", ["shock", "exposure"])
def test_commands_exist_use_arguments_and_only_known_tools(name):
    path = PLUGIN / "commands" / f"{name}.md"
    meta = _frontmatter(path)
    assert meta["description"].strip() and meta["argument-hint"].strip()
    body = path.read_text()
    assert "$ARGUMENTS" in body
    called = set(re.findall(r"[Cc]all `(\w+)`", body))
    assert called, "command should call at least one AYVID tool"
    assert called <= SERVER_TOOLS, called - SERVER_TOOLS


def test_shock_command_covers_the_required_steps():
    body = (PLUGIN / "commands" / "shock.md").read_text().lower()
    for tool in SERVER_TOOLS:
        assert tool in body
    assert "prove the exposure thesis wrong" in body or "falsify" in body
    assert "no buy/sell/hold" in body


def test_skill_has_name_and_description():
    meta = _frontmatter(PLUGIN / "skills" / "shock-desk" / "SKILL.md")
    assert meta["name"].strip() == "shock-desk" and len(meta["description"].strip()) > 40


def test_readme_paths_exist():
    readme = (PLUGIN / "README.md").read_text()
    for rel in re.findall(r"\| `([^`]+)` \|", readme):
        assert (PLUGIN / rel).exists(), rel


def test_plugin_tools_match_the_server():
    pytest.importorskip("mcp")
    import anyio

    from integrations.mcp_server.client import AyvidClient
    from integrations.mcp_server.server import build_server

    listed = anyio.run(build_server(AyvidClient()).list_tools)
    assert {t.name for t in listed} == SERVER_TOOLS
