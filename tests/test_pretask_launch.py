"""Unit tests for PreTask CLI option parsing, stale-path fallback, smart waits, and BOM-safe MXU config reading."""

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

    assert pretask_launch.resolve_exe_path(str(real_exe), "launcher") == real_exe
    assert pretask_launch.resolve_exe_path("", "launcher") == discovered_exe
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
    cfg_file.write_text(json.dumps(payload), encoding="utf-8-sig")

    monkeypatch.chdir(tmp_path)
    found = pretask_launch._discover_from_mxu_config("client")
    assert client_exe in found


def test_launcher_and_enter_world_smart_wait_overrides_fit_16_10() -> None:
    launcher_ov = pretask_launch.build_launcher_flow_override()
    assert launcher_ov["PreTask_WaitDownloading"]["action"] == "DoNothing"
    assert launcher_ov["PreTask_WaitLauncherLogin"]["action"] == "DoNothing"

    world_ov = pretask_launch.build_enter_world_override(auto_monthly_card=False)
    assert world_ov["SP_StartGame_ClickMonthlyCard"]["enabled"] is False
    assert world_ov["SP_StartGame_WaitManualLogin"]["action"] == "DoNothing"
    assert world_ov["SP_StartGame_WaitDownloading"]["action"] == "DoNothing"

    for ov in (launcher_ov, world_ov):
        for name, node in ov.items():
            roi = node.get("roi")
            if isinstance(roi, list) and len(roi) == 4:
                x, y, w, h = roi
                assert 0 <= x < 1152 and 0 <= y < 720, f"{name} origin out of 16:10 bounds"
                if w > 0:
                    assert x + w <= 1152, f"{name} x+w={x + w} > 1152"
                if h > 0:
                    assert y + h <= 720, f"{name} y+h={y + h} > 720"

    assert "PreTask_ClickStart_FullWindow" in launcher_ov
    assert launcher_ov["PreTask_ClickStart_FullWindow"]["roi"] == [0, 0, 0, 0]


def test_select_largest_window_prefers_largest_matching_area(monkeypatch) -> None:
    import win32_utils

    sizes = {101: (200, 150), 102: (800, 600), 103: (1280, 720), 104: (0, 0)}
    monkeypatch.setattr(win32_utils, "get_client_size", lambda hwnd: sizes.get(hwnd, (0, 0)))

    assert win32_utils.select_largest_window([101, 102, 103, 104], min_w=400, min_h=300) == 103
    assert win32_utils.select_largest_window([101, 104], min_w=400, min_h=300) is None


def test_is_frame_blank_detects_none_empty_black_and_valid() -> None:
    import numpy as np

    assert pretask_launch.is_frame_blank(None) is True
    assert pretask_launch.is_frame_blank(np.zeros((0, 0, 3), dtype=np.uint8)) is True
    assert pretask_launch.is_frame_blank(np.zeros((100, 100, 3), dtype=np.uint8)) is True
    assert pretask_launch.is_frame_blank(np.full((100, 100, 3), 128, dtype=np.uint8)) is True

    valid = np.zeros((100, 100, 3), dtype=np.uint8)
    valid[:50, :, :] = 200
    assert pretask_launch.is_frame_blank(valid) is False


def test_check_privilege_for_window_aborts_when_uipi_blocked(monkeypatch, capsys) -> None:
    monkeypatch.setattr(pretask_launch, "is_uipi_blocked", lambda hwnd: True)
    monkeypatch.setattr(pretask_launch, "get_window_pid", lambda hwnd: 4242)

    assert pretask_launch.check_privilege_for_window(0x1234, "官方启动器") is False
    err = capsys.readouterr().err
    assert "权限不足" in err
    assert "官方启动器" in err
    assert "以管理员身份运行" in err


def test_connect_launcher_controller_falls_back_on_black_frame(monkeypatch) -> None:
    import numpy as np

    black = np.zeros((32, 32, 3), dtype=np.uint8)
    valid = np.zeros((32, 32, 3), dtype=np.uint8)
    valid[:16, :, :] = 240
    created_methods: list[object] = []

    class _FakeWaiter:
        def __init__(self, succeeded: bool, value=None) -> None:
            self.succeeded = succeeded
            self._value = value

        def wait(self):
            return self

        def get(self):
            return self._value

    class _FakeController:
        def __init__(self, hWnd, screencap_method, mouse_method, keyboard_method) -> None:
            self.screencap_method = screencap_method
            created_methods.append(screencap_method)

        def post_connection(self):
            return _FakeWaiter(True)

        def post_screencap(self):
            if self.screencap_method == pretask_launch.MaaWin32ScreencapMethodEnum.FramePool:
                return _FakeWaiter(True, black)
            return _FakeWaiter(True, valid)

    monkeypatch.setattr(pretask_launch, "Win32Controller", _FakeController)
    ctrl, method_name, img = pretask_launch.connect_launcher_controller(0x100)

    assert ctrl is not None
    assert method_name == "PrintWindow"
    assert img is valid
    assert len(created_methods) == 2


def test_click_start_in_launcher_aborts_immediately_on_uipi_block(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(pretask_launch, "restore_window", lambda hwnd: None)
    monkeypatch.setattr(pretask_launch.time, "sleep", lambda sec: None)
    monkeypatch.setattr(pretask_launch, "check_privilege_for_window", lambda hwnd, label: False)

    connect_called = False

    def _unexpected_connect(hwnd: int):
        nonlocal connect_called
        connect_called = True
        return None, "", None

    monkeypatch.setattr(pretask_launch, "connect_launcher_controller", _unexpected_connect)

    assert pretask_launch.click_start_in_launcher(0x200, tmp_path) is False
    assert connect_called is False


def test_click_start_in_launcher_retries_until_verified(monkeypatch, tmp_path: Path) -> None:
    class _FakeNode:
        def __init__(self, name: str, completed: bool = True) -> None:
            self.name = name
            self.completed = completed

    class _FakeDetail:
        def __init__(self, nodes) -> None:
            self.nodes = nodes

    class _FakeWaiter:
        def __init__(self, succeeded: bool = True, value=None) -> None:
            self.succeeded = succeeded
            self._value = value

        def wait(self):
            return self

        def get(self):
            return self._value

    class _FakeResource:
        def post_bundle(self, path):
            return _FakeWaiter(True)

    task_calls = 0

    class _FakeTasker:
        inited = True

        def bind(self, res, ctrl) -> None:
            pass

        def post_task(self, entry, override):
            nonlocal task_calls
            task_calls += 1
            return _FakeWaiter(True, _FakeDetail([_FakeNode("PreTask_ClickStart_FullWindow", True)]))

    verify_results = iter([False, True])

    monkeypatch.setattr(pretask_launch, "restore_window", lambda hwnd: None)
    monkeypatch.setattr(pretask_launch.time, "sleep", lambda sec: None)
    monkeypatch.setattr(pretask_launch, "check_privilege_for_window", lambda hwnd, label: True)
    monkeypatch.setattr(pretask_launch, "get_client_size", lambda hwnd: (1280, 720))
    monkeypatch.setattr(pretask_launch, "connect_launcher_controller", lambda hwnd: (object(), "FramePool", None))
    monkeypatch.setattr(pretask_launch, "Resource", _FakeResource)
    monkeypatch.setattr(pretask_launch, "Tasker", _FakeTasker)
    monkeypatch.setattr(pretask_launch, "verify_launcher_click_triggered", lambda hwnd: next(verify_results))

    assert pretask_launch.click_start_in_launcher(0x300, tmp_path) is True
    assert task_calls == 2


def test_is_launcher_window_title_supports_cn_and_global() -> None:
    import win32_utils

    for title in (
        "白银之城",
        "白银之城Global",
        "白银之城 Global",
        "白銀之城",
        "白銀之城Global",
        "Silver Palace",
        "SilverPalace",
        "Silver Palace Global",
    ):
        assert win32_utils.is_launcher_window_title(title) is True, f"expected match for {title!r}"

    for non_launcher in ("", "OK-SP · 白银之城助手", "白银之城 - Google Chrome", "SilverPalaceHelper"):
        assert win32_utils.is_launcher_window_title(non_launcher) is False, f"unexpected match for {non_launcher!r}"


def test_discover_global_launcher_from_mxu_config(tmp_path: Path, monkeypatch) -> None:
    root = tmp_path / "SilverPalaceLauncherGlobal"
    launcher_exe = root / "1.2.9.0" / "SilverPalaceLauncherGlobal.exe"
    launcher_exe.parent.mkdir(parents=True)
    launcher_exe.write_bytes(b"")
    client_exe = root / "Silver Palace" / "SilverPalaceClient.exe"
    client_exe.parent.mkdir(parents=True)
    client_exe.write_bytes(b"")

    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir()
    cfg_file = cfg_dir / "mxu-MaaSP.json"
    payload = {"instances": [{"savedDevice": {"connectedProgramPath": str(client_exe)}}]}
    cfg_file.write_text(json.dumps(payload), encoding="utf-8-sig")

    monkeypatch.chdir(tmp_path)
    assert launcher_exe in pretask_launch._discover_from_mxu_config("launcher")
    launcher_ov = pretask_launch.build_launcher_flow_override()
    assert "Start Game" in launcher_ov["PreTask_ClickStart"]["expected"]
    assert "PreTask_LauncherRunning" in launcher_ov
    assert "OK" not in launcher_ov["PreTask_DismissLauncherError"]["expected"].split("|")


def test_find_launcher_exes_falls_back_to_root_launcher_exe(tmp_path: Path) -> None:
    root = tmp_path / "Silver Palace"
    root.mkdir()
    fallback = root / "Launcher.exe"
    fallback.write_bytes(b"")
    assert pretask_launch._find_launcher_exes_in_dir(root) == [fallback]


def test_click_start_accepts_disappeared_button_after_ocr_click(monkeypatch, tmp_path: Path) -> None:
    class _FakeNode:
        def __init__(self, name: str, completed: bool = True) -> None:
            self.name = name
            self.completed = completed

    class _FakeDetail:
        def __init__(self, nodes) -> None:
            self.nodes = nodes

    class _FakeWaiter:
        def __init__(self, succeeded: bool = True, value=None) -> None:
            self.succeeded = succeeded
            self._value = value

        def wait(self):
            return self

        def get(self):
            return self._value

    class _FakeResource:
        def post_bundle(self, path):
            return _FakeWaiter(True)

    blind_clicked = False

    class _FakeCtrl:
        def post_click(self, x: int, y: int):
            nonlocal blind_clicked
            blind_clicked = True
            return _FakeWaiter(True)

    results = iter([_FakeDetail([_FakeNode("PreTask_ClickStart", True)]), _FakeDetail([])])

    class _FakeTasker:
        inited = True

        def bind(self, res, ctrl) -> None:
            pass

        def post_task(self, entry, override):
            return _FakeWaiter(True, next(results))

    monkeypatch.setattr(pretask_launch, "restore_window", lambda hwnd: None)
    monkeypatch.setattr(pretask_launch.time, "sleep", lambda sec: None)
    monkeypatch.setattr(pretask_launch, "check_privilege_for_window", lambda hwnd, label: True)
    monkeypatch.setattr(pretask_launch, "get_client_size", lambda hwnd: (1280, 720))
    monkeypatch.setattr(pretask_launch, "connect_launcher_controller", lambda hwnd: (_FakeCtrl(), "FramePool", None))
    monkeypatch.setattr(pretask_launch, "Resource", _FakeResource)
    monkeypatch.setattr(pretask_launch, "Tasker", _FakeTasker)
    monkeypatch.setattr(pretask_launch, "verify_launcher_click_triggered", lambda hwnd: False)

    assert pretask_launch.click_start_in_launcher(0x400, tmp_path) is True
    assert blind_clicked is False


def test_launcher_running_precedes_click_start_and_launch_is_anchored() -> None:
    import re

    ov = pretask_launch.build_launcher_flow_override()
    next_list = ov["PreTask_LauncherFlow"]["next"]
    assert next_list.index("PreTask_LauncherRunning") < next_list.index("PreTask_ClickStart")

    start_re = re.compile(ov["PreTask_ClickStart"]["expected"])
    assert start_re.search("开始游戏")
    assert start_re.search("START GAME")
    assert start_re.search("Launch")
    assert start_re.search("LAUNCH")
    assert not start_re.search("Launching")
    assert not start_re.search("Silver Palace Launcher")
    assert not start_re.search("Official Launch Event")

    running_re = re.compile(ov["PreTask_LauncherRunning"]["expected"])
    assert running_re.search("Launching")
    assert running_re.search("IN GAME")
    assert running_re.search("游戏中")


def test_find_launcher_exes_sorts_versions_numerically(tmp_path: Path) -> None:
    root = tmp_path / "SilverPalaceLauncherGlobal"
    v9 = root / "1.2.9.0" / "SilverPalaceLauncherGlobal.exe"
    v10 = root / "1.2.10.0" / "SilverPalaceLauncherGlobal.exe"
    for p in (v9, v10):
        p.parent.mkdir(parents=True)
        p.write_bytes(b"")
    assert pretask_launch._find_launcher_exes_in_dir(root) == [v10, v9]


def test_save_error_frame_supports_non_ascii_path(tmp_path: Path, monkeypatch) -> None:
    import numpy as np

    cn_dir = tmp_path / "白银之城测试目录"
    cn_dir.mkdir()
    monkeypatch.chdir(cn_dir)

    img = np.zeros((32, 32, 3), dtype=np.uint8)
    img[:16, :, :] = 200
    saved = pretask_launch._save_error_frame(img, "test_cn")
    assert saved is not None
    assert saved.is_file()
    assert saved.read_bytes().startswith(b"\x89PNG")
