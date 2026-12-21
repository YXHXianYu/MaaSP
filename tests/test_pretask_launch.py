"""Unit tests for PreTask CLI option parsing, stale-path fallback, and BOM-safe MXU config reading."""

from __future__ import annotations

import json
from pathlib import Path

import pretask_launch


def test_parse_options() -> None:
    opts = pretask_launch.parse_options(["pretask_launch.py", '{"LaunchMode": "ViaLauncher", "AutoMonthlyCard": "No"}'])
    assert opts == {"LaunchMode": "ViaLauncher", "AutoMonthlyCard": "No"}
    assert pretask_launch.parse_options(["pretask_launch.py"]) == {}
    assert pretask_launch.parse_options(["pretask_launch.py", "{bad json}"]) == {}


def test_resolve_exe_path_prefers_existing_and_falls_back_on_stale(tmp_path: Path, monkeypatch) -> None:
    real_exe = tmp_path / "SilverPalaceLauncherCN.exe"
    real_exe.write_bytes(b"")
    discovered_exe = tmp_path / "1.2.9.0" / "SilverPalaceLauncherCN.exe"
    discovered_exe.parent.mkdir()
    discovered_exe.write_bytes(b"")

    monkeypatch.setattr(pretask_launch, "auto_find_exe", lambda kind: discovered_exe)

    # Valid user-configured path wins
    assert pretask_launch.resolve_exe_path(str(real_exe), "launcher") == real_exe
    # Empty path uses auto-discovery
    assert pretask_launch.resolve_exe_path("", "launcher") == discovered_exe
    # Stale path (e.g. old launcher version dir) automatically falls back to auto-discovery
    stale_path = tmp_path / "1.2.8.2416" / "SilverPalaceLauncherCN.exe"
    assert pretask_launch.resolve_exe_path(str(stale_path), "launcher") == discovered_exe


def test_discover_from_mxu_config_supports_utf8_bom(tmp_path: Path, monkeypatch) -> None:
    game_dir = tmp_path / "SilverPalaceLauncherCN" / "Silver Palace"
    game_dir.mkdir(parents=True)
    client_exe = game_dir / "SilverPalaceClient.exe"
    client_exe.write_bytes(b"")

    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir()
    cfg_file = cfg_dir / "mxu-MaaSP.json"
    payload = {"instances": [{"savedDevice": {"connectedProgramPath": str(client_exe)}}]}
    # Write with UTF-8 BOM (as Windows PowerShell 5.1 Set-Content -Encoding UTF8 produces)
    cfg_file.write_text(json.dumps(payload), encoding="utf-8-sig")

    monkeypatch.chdir(tmp_path)
    found = pretask_launch._discover_from_mxu_config("client")
    assert client_exe in found
