"""Exercise the sidecar protocol without running .NET or opening the game."""

from __future__ import annotations

import json
import io
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from src.utils import game_size, plugin_manager, sidecar_client

MOCK_SIDECAR = """\
import argparse
import json
import sys
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument('--serve', action='store_true', required=True)
parser.add_argument('--root', type=Path, required=True)
root = parser.parse_args().root
settings_file = root / 'tools' / 'soul' / 'settings.json'
stored = json.loads(settings_file.read_text(encoding='utf-8'))
settings = dict(workerLimit=stored['WorkerLimit'], chapterCandidates=stored['ChapterCandidates'])
status = dict(state='ready')
running = False
features = {
    'lastnight': dict(status=dict(state='ready'), settings=dict(minutes=5), running=False),
    'fishing': dict(status=dict(connected=False), settings=dict(castGauge=0.9), running=False),
    'territory': dict(status=dict(connected=False), settings=dict(recipeId=3), running=False),
    'practice': dict(status=dict(state='ready', queue=[]), running=False),
}

def send(kind, **fields):
    print(json.dumps(dict(type=kind, **fields), ensure_ascii=False), flush=True)

send('ready', version='1.0.0', features=['soul', *features], status=status, settings=settings,
     running=running, **features)
for line in sys.stdin:
    request = json.loads(line)
    cmd, request_id = request['cmd'], request['id']
    feature, _, action = cmd.partition('.')
    if cmd == 'ping':
        send('pong', id=request_id)
    elif cmd in ('soul.get_state', 'soul.configure'):
        if cmd == 'soul.configure':
            settings = {key: request[key] for key in ('workerLimit', 'chapterCandidates')}
        send('soul.state', id=request_id, settings=settings, status=status, running=running)
    elif cmd == 'soul.start':
        status = dict(state='planning', message='开始求解', player='旅人', resume=request['resume'])
        running = True
        send('soul.status', status=status, running=True)
        send('log', level='info', message='开始求解')
        print('标准错误日志', file=sys.stderr, flush=True)
        send('ack', id=request_id, cmd=cmd, ok=True)
    elif cmd == 'soul.pause':
        status = dict(state='paused')
        running = False
        send('ack', id=request_id, cmd=cmd, ok=True)
        send('soul.status', status=status, running=False)
    elif cmd.startswith('territory.layout.'):
        operation = action.removeprefix('layout.')
        payload = {key: value for key, value in request.items() if key not in ('cmd', 'id')}
        if operation in ('preview', 'craft', 'apply'):
            layout_status = dict(state='running', busy=True, **payload)
            send('territory.layout.status', status=layout_status, running=True)
            send('ack', id=request_id, cmd=cmd, ok=True)
        elif operation == 'stop':
            send('territory.layout.status', status=dict(state='stopped', busy=False), running=False)
            send(cmd, id=request_id, state='stopped')
        else:
            send(cmd, id=request_id, **payload)
    elif feature == 'practice':
        state = features[feature]
        if action == 'queue.set':
            state['status']['queue'] = request['jobs']
            send('practice.status', **state)
            send('practice.state', id=request_id, **state)
        elif action == 'state':
            send('practice.state', id=request_id, **state)
        else:
            state['running'] = action == 'start'
            state['status'].update(
                state={'refresh': 'ready', 'start': 'running', 'stop': 'stopped'}[action],
                connected=action != 'stop',
                busy=state['running'],
            )
            send('practice.status', **state)
            send('ack', id=request_id, cmd=cmd, ok=True)
    elif feature in features:
        state = features[feature]
        if action in ('get_state', 'configure'):
            if action == 'configure':
                state['settings'] = request['settings']
            send(feature + '.state', id=request_id, **state)
        elif action in ('read', 'connect'):
            busy_status = dict(busyOp='read') if action == 'read' else dict(busy=True)
            send(feature + '.status', status=busy_status, running=False)
            state['status'] = dict(hasCapture=True, state='ready') if action == 'read' else dict(
                connected=True, busy=False)
            send(feature + '.status', status=state['status'], running=False)
            send('ack', id=request_id, cmd=cmd, ok=True)
        elif action in ('start', 'optimize', 'save'):
            state['running'] = True
            send('ack', id=request_id, cmd=cmd, ok=True)
        elif action == 'stop':
            state.update(running=False, status=dict(state='stopped'))
            send(feature + '.status', status=state['status'], running=False)
            send('ack', id=request_id, cmd=cmd, ok=True)
    elif cmd == 'shutdown':
        send('ack', id=request_id, cmd=cmd, ok=True)
        break
    else:
        send('error', id=request_id, code='invalid_command', message='未知命令')
"""


class SidecarClientTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.enterContext(mock.patch.dict(sidecar_client._clients, clear=True))
        self.enterContext(mock.patch.object(sidecar_client, "_read_game_window", return_value=None))
        self.enterContext(mock.patch.object(sidecar_client, "_game_window_identity", return_value=None))
        self.enterContext(mock.patch.dict(game_size._last_supported, clear=True))
        self.enterContext(mock.patch.dict(game_size._pending_drift, clear=True))
        self.addCleanup(sidecar_client.stop_all_if_loaded)

    def test_settings_defaults_validation_and_schema(self):
        defaults = {"workerLimit": 3, "chapterCandidates": [3000, 3000, 3000, 10000, 3000]}
        self.assertEqual(
            self.root / "configs" / "sidecar_data", sidecar_client.sidecar_data_root(self.root)
        )
        path = sidecar_client.soul_settings_path(self.root)
        self.assertEqual(
            self.root / "configs" / "sidecar_data" / "tools" / "soul" / "settings.json", path
        )
        self.assertEqual(defaults, sidecar_client.load_soul_settings(self.root))
        self.assertEqual(defaults, sidecar_client.normalize_soul_settings(99, []))
        normalized = {"workerLimit": 1, "chapterCandidates": [1000, 3000, 30000, 10000, 3000]}
        values = [1000, 42, 30000, "3000", 3000, 10000]
        self.assertEqual(normalized, sidecar_client.normalize_soul_settings(0, values))
        self.assertEqual(normalized, sidecar_client.save_soul_settings(0, values, self.root))
        self.assertEqual(
            {"WorkerLimit": 1, "ChapterCandidates": normalized["chapterCandidates"]},
            json.loads(path.read_text(encoding="utf-8")),
        )
        self.assertEqual(normalized, sidecar_client.load_soul_settings(self.root))
        path.write_text(json.dumps(normalized), encoding="utf-8-sig")
        self.assertEqual(normalized, sidecar_client.load_soul_settings(self.root))
        for malformed in (
            "{broken",
            "[]",
            '"wrong type"',
            '{"WorkerLimit": null, "ChapterCandidates": {}}',
        ):
            with self.subTest(malformed=malformed):
                path.write_text(malformed, encoding="utf-8")
                self.assertEqual(defaults, sidecar_client.load_soul_settings(self.root))

    def test_idle_operations_never_spawn(self):
        with mock.patch.object(sidecar_client.subprocess, "Popen") as popen:
            self.assertFalse(sidecar_client.is_busy())
            sidecar_client.stop_all_if_loaded()
            self.assertEqual({}, sidecar_client._clients)
            client = sidecar_client.get_sidecar_client(self.root)
            self.assertIs(client, sidecar_client.get_sidecar_client(self.root))
            self.assertFalse(client.get_state()["running"])
            self.assertTrue(client.pause_soul()["ok"])
            self.assertEqual(2, client.configure_soul(2, [1000] * 5)["settings"]["workerLimit"])
            self.assertEqual(
                [1000] * 5, sidecar_client.load_soul_settings(self.root)["chapterCandidates"]
            )
            sidecar_client.stop_all_if_loaded()
            popen.assert_not_called()

    def test_layout_rpc_commands_and_busy_state(self):
        client = self.install_mock()
        client.configure_soul(1, [1000] * 5)
        events = []
        client.subscribe(on_status=events.append)
        layout_path = self.root / "布局.dwlayout"
        calls = [
            (client.territory_layout_state, (), "state", {}),
            (client.territory_layout_generate_preset, (), "generate_preset", {"clearMode": 0}),
            (
                client.territory_layout_import_code,
                ("BD2L1.fixture", 1),
                "import_code",
                {"code": "BD2L1.fixture", "clearMode": 1},
            ),
            (
                client.territory_layout_export_code,
                (True,),
                "export_code",
                {"fromCurrentWorld": True},
            ),
            (
                client.territory_layout_load_file,
                (layout_path, 2),
                "load_file",
                {"path": str(layout_path), "clearMode": 2},
            ),
            (
                client.territory_layout_save_file,
                (layout_path,),
                "save_file",
                {"path": str(layout_path), "fromCurrentWorld": False},
            ),
            (client.territory_layout_set_clear_mode, (1,), "set_clear_mode", {"clearMode": 1}),
        ]
        with mock.patch.object(sidecar_client, "_check_ok_script_idle"):
            for method, args, action, payload in calls:
                with self.subTest(action=action):
                    reply = method(*args)
                    self.assertEqual(f"territory.layout.{action}", reply.pop("type"))
                    self.assertTrue(reply.pop("id"))
                    self.assertEqual(payload, reply)
            for method, action, mode in (
                (client.territory_layout_preview, "preview", 0),
                (client.territory_layout_craft, "craft", 1),
                (client.territory_layout_apply, "apply", 2),
            ):
                with self.subTest(action=action):
                    self.assertEqual(f"territory.layout.{action}", method(mode)["cmd"])
                    self.assertTrue(client.any_active())
                    self.assertTrue(client.is_feature_busy("territory"))
                    self.assertEqual("territory", client.active_feature())
                    self.assertFalse(client.feature_snapshot("territory")["running"])
                    with self.assertRaises(RuntimeError):
                        client.start_territory()
                    self.assertEqual("stopped", client.territory_layout_stop()["state"])
                    self.assertFalse(client.any_active())
        statuses = [
            event["status"] for event in events if event["type"] == "territory.layout.status"
        ]
        self.assertEqual([0, 1, 2], [status["clearMode"] for status in statuses if status["busy"]])

    def test_practice_rpc_cached_state_and_minimized_guard(self):
        client = self.install_mock()
        client.configure_soul(1, [1000] * 5)
        self.assertFalse(client.any_active())
        self.assertEqual("ready", client.practice_snapshot()["status"]["state"])
        self.assertTrue(client.stop_practice()["ok"])
        self.assertEqual("stopped", client.territory_layout_stop()["state"])
        self.assertFalse(client.is_process_alive())
        feature_keys = {
            item.key
            for item in plugin_manager.PLUGIN_CATALOG[plugin_manager.DOTNET_SIDECAR_ID].features
        }
        self.assertNotIn("practice", feature_keys)
        self.assertEqual("天赋技能练习（扩展）", sidecar_client.FEATURE_TITLES["practice"])

        jobs = [{"kind": 2, "character": 101, "achievement": False, "continuePastCap": True}]
        reply = client.set_practice_queue(jobs)
        self.assertEqual("practice.state", reply["type"])
        self.assertEqual(jobs, reply["status"]["queue"])
        self.assertEqual(jobs, client.practice_snapshot()["status"]["queue"])
        self.assertFalse(client.any_active())
        with mock.patch.object(sidecar_client, "_check_ok_script_idle"):
            self.assertEqual("practice.refresh", client.refresh_practice()["cmd"])
            self.assertTrue(client.practice_snapshot()["status"]["connected"])
            self.assertTrue(client.any_active())
            self.assertIsNone(client.active_feature())
            self.assertEqual("practice.start", client.start_practice()["cmd"])
            self.assertEqual("practice", client.active_feature())
            self.assertTrue(client.practice_snapshot()["running"])
            self.assertTrue(client.stop_practice()["ok"])
        self.assertEqual("stopped", client.practice_snapshot()["status"]["state"])
        self.assertFalse(client.any_active())
        client.shutdown()
        self.assertFalse(client.any_active())

    def feature_path(self, feature):
        return self.root / "configs" / "sidecar_data" / "tools" / feature / "settings.json"

    def test_lastnight_settings_offline_use_the_dto_schema(self):
        client = sidecar_client.SidecarClient(self.root)
        settings = {"minutes": -5, "threads": 99, "intensity": "full", "applyMainOptions": True}
        expected = {"minutes": 1, "threads": 32, "intensity": "full", "applyMainOptions": True}
        with mock.patch.object(sidecar_client.subprocess, "Popen") as popen:
            self.assertEqual(
                {"minutes": 5, "threads": 0, "intensity": "balanced", "applyMainOptions": False},
                sidecar_client.load_lastnight_settings(self.root),
            )
            self.assertEqual(expected, sidecar_client.normalize_lastnight_settings(settings))
            self.assertEqual(expected, sidecar_client.save_lastnight_settings(settings, self.root))
            self.assertEqual(expected, client.get_lastnight_state()["settings"])
            self.assertEqual(expected, json.loads(self.feature_path("lastnight").read_text()))
            self.assertTrue(client.stop_lastnight()["ok"])
            popen.assert_not_called()

    def test_fishing_settings_offline_preserve_native_retention_rules(self):
        path = self.feature_path("fishing")
        path.parent.mkdir(parents=True)
        path.write_text('{"KeepLockedOnly": true}', encoding="utf-8")
        self.assertFalse(sidecar_client.load_fishing_settings(self.root)["keepLegendary"])
        retention = {
            "KeepLocked": False,
            "SizeLocked": False,
            "SizeRules": [{"FishId": 1, "Mode": 2}],
        }
        path.write_text(json.dumps({"Retention": retention}), encoding="utf-8")
        client = sidecar_client.SidecarClient(self.root)
        settings = sidecar_client.load_fishing_settings(self.root)
        self.assertFalse(settings["keepLocked"])
        settings.update(nextCastMilliseconds=70000, castGauge=float("nan"), targetMapGroupId=-5)
        with mock.patch.object(sidecar_client.subprocess, "Popen") as popen:
            normalized = sidecar_client.normalize_fishing_settings(settings)
            self.assertEqual(60000, normalized["nextCastMilliseconds"])
            self.assertEqual(0.9, normalized["castGauge"])
            self.assertEqual(0, normalized["targetMapGroupId"])
            self.assertEqual(normalized, client.configure_fishing(settings)["settings"])
            self.assertEqual(normalized, client.get_fishing_state()["settings"])
            stored = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(60000, stored["NextCastMilliseconds"])
            self.assertNotIn("KeepLocked", stored)
            for key, value in retention.items():
                self.assertEqual(value, stored["Retention"][key])
            self.assertTrue(client.stop_fishing()["ok"])
            popen.assert_not_called()

    def test_territory_settings_offline_preserve_native_batch_and_budget(self):
        path = self.feature_path("territory")
        path.parent.mkdir(parents=True)
        path.write_text('{"PlantingBudget": 1400, "CookingSaleBatch": 250}', encoding="utf-8")
        client = sidecar_client.SidecarClient(self.root)
        settings = sidecar_client.load_territory_settings(self.root)
        self.assertEqual(0, settings["plantingBudget"])
        settings.update(plantingBudget=1400, sellThreshold=9999, intervalMs=55, recipeId=-5)
        with mock.patch.object(sidecar_client.subprocess, "Popen") as popen:
            normalized = sidecar_client.normalize_territory_settings(settings)
            self.assertEqual(100, normalized["intervalMs"])
            self.assertEqual(9900, normalized["sellThreshold"])
            self.assertEqual(3, normalized["recipeId"])
            self.assertEqual(normalized, client.configure_territory(settings)["settings"])
            self.assertEqual(normalized, client.get_territory_state()["settings"])
            stored = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(1400, stored["PlantingBudget"])
            self.assertEqual(250, stored["CookingSaleBatch"])
            self.assertTrue(stored["PlantingBudgetDefaultsApplied"])
            self.assertTrue(client.stop_territory()["ok"])
            popen.assert_not_called()

    def install_mock(self):
        plugin_id = plugin_manager.DOTNET_SIDECAR_ID
        spec = plugin_manager.get_plugin_spec(plugin_id)
        install_dir = plugin_manager.plugin_dir(plugin_id, self.root)
        install_dir.mkdir(parents=True)
        (install_dir / spec.entry_rel).touch()
        plugin_manager.set_plugin_enabled(plugin_id, True, self.root)
        script = self.root / "mock_sidecar.py"
        script.write_text(MOCK_SIDECAR, encoding="utf-8")
        client = sidecar_client.get_sidecar_client(self.root)
        launch = client._launch_command
        self.enterContext(
            mock.patch.object(
                client,
                "_launch_command",
                side_effect=lambda entry: [
                    sys.executable,
                    "-X",
                    "utf8",
                    str(script),
                    *launch(entry)[1:],
                ],
            )
        )
        return client

    def test_jsonl_lifecycle_and_callbacks(self):
        client = self.install_mock()
        client.configure_soul(1, [1000] * 5)
        events, logs, errors, exits = [], [], [], []
        paused, exit_received = threading.Event(), threading.Event()

        def status(event):
            events.append(event)
            if event["status"]["state"] == "paused":
                paused.set()

        def log(level, message):
            logs.append((level, message))

        def exited(code):
            exits.append(code)
            exit_received.set()

        client.subscribe(on_status=status, on_log=log, on_exit=exited, on_error=errors.append)
        self.assertFalse(client.is_process_alive())
        self.assertEqual("ready", client.ensure_started()["type"])
        self.assertEqual("pong", client.send_command("ping")["type"])
        self.assertEqual(1, client.get_state()["settings"]["workerLimit"])
        self.assertFalse(sidecar_client.is_busy())
        self.assertEqual(2, client.configure_soul(2, [30000] * 5)["settings"]["workerLimit"])
        self.assertEqual(
            [30000] * 5, sidecar_client.load_soul_settings(self.root)["chapterCandidates"]
        )
        with (
            mock.patch("src.ui.shell.data.busy", return_value=False),
            mock.patch("src.utils.clone_desktop.in_clone", return_value=False),
            mock.patch("src.ui.shell.clone_flow.busy_in_clone", return_value=False),
        ):
            self.assertEqual("soul.start", client.start_soul(resume=False)["cmd"])
        self.assertTrue(sidecar_client.is_busy())
        self.assertEqual("旅人", client.get_state()["status"]["player"])
        self.assertTrue(
            any(e["type"] == "soul.status" and e["status"].get("resume") is False for e in events)
        )
        self.assertIn(("info", "开始求解"), logs)
        with self.assertRaisesRegex(RuntimeError, "未知命令"):
            client.send_command("unknown")
        self.assertTrue(client.pause_soul()["ok"])
        self.assertTrue(paused.wait(5))
        self.assertFalse(sidecar_client.is_busy())
        client.shutdown()
        self.assertFalse(client.is_process_alive())
        self.assertTrue(exit_received.wait(5))
        self.assertEqual([0], exits)
        self.assertNotIn(("warn", "标准错误日志"), logs)
        self.assertEqual(["未知命令"], errors)
        self.assertEqual("soul.state", client.get_state(auto_start=True)["type"])
        self.assertTrue(client.is_process_alive())

    def test_stderr_is_debug_only(self):
        listener = mock.Mock()
        client = sidecar_client.SidecarClient(self.root, on_log=listener)
        process = sidecar_client._Process(SimpleNamespace(stderr=io.StringIO("TapManifest diagnostics\n")))
        with (
            self.assertLogs(sidecar_client.logger, level="DEBUG") as diagnostics,
            mock.patch.object(sidecar_client.unified_log, "emit") as emit,
            mock.patch.object(sidecar_client.problem_report, "record_external_run") as feedback,
        ):
            client._read_stderr(process)
        self.assertIn("sidecar stderr: TapManifest diagnostics", diagnostics.output[0])
        listener.assert_not_called()
        emit.assert_not_called()
        feedback.assert_not_called()

    def test_restores_unsupported_drift_once_when_status_ends_or_process_exits(self):
        for outcome in ("status", "exit", "closed_or_minimized_or_fullscreen", "supported", "replacement"):
            with self.subTest(outcome=outcome):
                client = sidecar_client.SidecarClient(self.root)
                process = sidecar_client._Process(SimpleNamespace(poll=lambda: None, stdin=mock.Mock()))
                process.ready.set_result({"type": "ready"})
                client._process = process

                def request(*_):
                    client._receive(process, {"type": "soul.status", "status": {"state": "planning"}, "running": True})
                    return {"type": "ack", "ok": True}

                after = {
                    "closed_or_minimized_or_fullscreen": None,
                    "supported": (10, 20, (2560, 1440)),
                    "replacement": (10, 21, (1536, 864)),
                }.get(outcome, (10, 20, (1536, 864)))
                with (
                    mock.patch.object(sidecar_client, "_check_ok_script_idle"),
                    mock.patch.object(sidecar_client, "_read_game_window", side_effect=[(10, 20, (1920, 1080)), after]),
                    mock.patch.object(sidecar_client.problem_report, "record_external_run"),
                    mock.patch.object(client, "_request", side_effect=request),
                    mock.patch("src.ui.manual_resolution.resize_game_window", return_value=SimpleNamespace(changed=True)) as resize,
                ):
                    client.start_soul(resume=False)
                    terminal = {"type": "soul.status", "status": {"state": "complete"}, "running": False}
                    if outcome == "exit":
                        client._finish(process, 1)
                    else:
                        client._receive(process, terminal)
                        client._receive(process, terminal)
                    if outcome in ("status", "exit"):
                        resize.assert_called_once_with(mock.ANY, (1920, 1080), hwnd=10, executor=None)
                    else:
                        resize.assert_not_called()

    def test_fishing_connect_start_stop_keeps_the_baseline_across_drift(self):
        client = self.install_mock()
        client.configure_soul(1, [1000] * 5)
        target = (1920, 1080)
        window = mock.Mock(return_value=(10, 20, target))
        with (
            mock.patch.object(sidecar_client, "_read_game_window", window),
            mock.patch("src.ui.manual_resolution.resize_game_window", return_value=SimpleNamespace(changed=True)) as resize,
        ):
            client.connect_fishing()
            resize.assert_not_called()
            window.return_value = (10, 20, (1536, 864))
            client.start_fishing()
            client.stop_fishing()
            resize.assert_called_once_with(mock.ANY, target, hwnd=10, executor=None)

    def test_minimized_start_uses_known_or_saved_size_and_restores_or_queues_at_stop(self):
        client = self.install_mock()
        client.configure_soul(1, [1000] * 5)
        for finish_minimized in (False, True):
            with self.subTest(finish_minimized=finish_minimized):
                hwnd, pid = 11 + int(finish_minimized), 20
                target = (1920, 1080)
                if finish_minimized:
                    game_size.note_window_size(hwnd, target)
                with (
                    mock.patch.object(game_size, "saved_size", return_value=None if finish_minimized else target),
                    mock.patch.object(sidecar_client, "_game_window_identity", return_value=(hwnd, pid, True)),
                    mock.patch.object(sidecar_client, "_read_game_window", return_value=None) as window,
                    mock.patch("src.ui.manual_resolution.resize_game_window", return_value=SimpleNamespace(changed=True)) as resize,
                    mock.patch.object(sidecar_client.unified_log, "emit") as emit,
                ):
                    client.start_fishing()
                    if not finish_minimized:
                        window.return_value = (hwnd, pid, (1536, 864))
                    client.stop_fishing()
                    if finish_minimized:
                        resize.assert_not_called()
                        self.assertEqual(game_size.pending_drift_restore(hwnd), target)
                    else:
                        resize.assert_called_once_with(mock.ANY, target, hwnd=hwnd, executor=None)
                        emit.assert_any_call("已将游戏窗口恢复为 1920×1080。", source="自动钓鱼", category="plugin", at=mock.ANY, run_id=mock.ANY)
                        self.assertIsNone(game_size.pending_drift_restore(hwnd))
                client.shutdown()

    def test_soul_refuses_local_or_clone_run_before_startup(self):
        client = sidecar_client.SidecarClient(self.root)
        with (
            mock.patch.object(client, "ensure_started") as ensure,
            mock.patch("src.ui.shell.data.busy", return_value=True) as busy,
            mock.patch("src.utils.clone_desktop.in_clone", return_value=False),
            mock.patch("src.ui.shell.clone_flow.busy_in_clone", return_value=True),
        ):
            for local_busy in (True, False):
                busy.return_value = local_busy
                with (
                    self.subTest(local_busy=local_busy),
                    self.assertRaisesRegex(RuntimeError, sidecar_client.SOUL_START_BLOCKED),
                ):
                    client.start_soul()
            ensure.assert_not_called()

    def test_feature_states_acknowledgements_and_mutual_exclusion(self):
        client = self.install_mock()
        client.configure_soul(2, [1000] * 5)
        observed_busy = []

        def observe(event):
            if event["type"].endswith(".status"):
                feature = event["type"].split(".")[0]
                observed_busy.append((feature, client.is_feature_busy(feature)))

        client.subscribe(on_status=observe)
        with (
            mock.patch("src.ui.shell.data.busy", return_value=False),
            mock.patch("src.ui.shell.data.og", return_value=None),
            mock.patch("src.utils.clone_desktop.in_clone", return_value=False),
            mock.patch("src.ui.shell.clone_flow.busy_in_clone", return_value=False),
        ):
            client.ensure_started()
            self.assertEqual(5, client.feature_snapshot("lastnight")["settings"]["minutes"])
            self.assertEqual(0.9, client.feature_snapshot("fishing")["settings"]["castGauge"])
            self.assertEqual(3, client.feature_snapshot("territory")["settings"]["recipeId"])
            for feature, settings, connect, start in (
                ("lastnight", {"minutes": 15}, "read", "optimize"),
                ("fishing", {"targetMapGroupId": 7}, "connect", "start"),
                ("territory", {"recipeId": 9}, "connect", "start"),
            ):
                with self.subTest(feature=feature):
                    configure = getattr(client, f"configure_{feature}")
                    get_state = getattr(client, f"get_{feature}_state")
                    self.assertEqual(f"{feature}.state", configure(settings)["type"])
                    for key, value in settings.items():
                        self.assertEqual(value, get_state()["settings"][key])
                    self.assertEqual(
                        f"{feature}.{connect}", getattr(client, f"{connect}_{feature}")()["cmd"]
                    )
                    self.assertTrue(client.feature_snapshot(feature)["status"])
                    self.assertIsNone(sidecar_client.active_feature())
                    self.assertEqual(
                        f"{feature}.{start}", getattr(client, f"{start}_{feature}")()["cmd"]
                    )
                    self.assertTrue(sidecar_client.is_busy())
                    self.assertTrue(client.is_running_task())
                    self.assertTrue(sidecar_client.is_feature_busy(feature))
                    self.assertEqual(feature, client.active_feature())
                    self.assertEqual(feature, sidecar_client.active_feature())
                    self.assertFalse(sidecar_client.is_feature_busy("soul"))
                    with self.assertRaisesRegex(
                        RuntimeError, sidecar_client.FEATURE_TITLES[feature]
                    ):
                        client.start_soul()
                    getattr(client, f"stop_{feature}")()
                    self.assertFalse(sidecar_client.is_busy())
                    self.assertEqual("stopped", client.feature_snapshot(feature)["status"]["state"])
            self.assertEqual("lastnight.save", client.save_lastnight()["cmd"])
            self.assertEqual("lastnight", client.active_feature())
            self.assertEqual("soul.state", client.snapshot()["type"])
            client.shutdown()
            self.assertIsNone(client.active_feature())
        self.assertTrue(
            all(
                (feature, True) in observed_busy
                for feature in (
                    "lastnight",
                    "fishing",
                    "territory",
                )
            )
        )

    def test_all_live_commands_refuse_ok_script_work_before_startup(self):
        client = sidecar_client.get_sidecar_client(self.root)
        controller = SimpleNamespace(starting=False)
        context = SimpleNamespace(app=SimpleNamespace(start_controller=controller))
        with (
            mock.patch.object(client, "ensure_started") as ensure,
            mock.patch.object(client, "send_command") as send,
            mock.patch("src.ui.shell.data.busy") as busy,
            mock.patch("src.ui.shell.data.og", return_value=context),
            mock.patch("src.utils.clone_desktop.in_clone", return_value=False) as in_clone,
            mock.patch("src.ui.shell.clone_flow.busy_in_clone") as clone_busy,
        ):
            commands = (
                client.start_soul,
                client.read_lastnight,
                client.optimize_lastnight,
                client.save_lastnight,
                client.connect_fishing,
                client.start_fishing,
                client.connect_territory,
                client.start_territory,
            )
            for operation in commands:
                for blocker in ("busy", "starting", "clone"):
                    with self.subTest(operation=operation.__name__, blocker=blocker):
                        busy.return_value = blocker == "busy"
                        controller.starting = blocker == "starting"
                        clone_busy.return_value = blocker == "clone"
                        with self.assertRaisesRegex(RuntimeError, "日常/脚本任务正在运行"):
                            operation()
            ensure.assert_not_called()
            send.assert_not_called()
            in_clone.return_value = True
            client.connect_territory()
            send.assert_called_once_with("territory.connect", None, 15.0)

    def test_actions_refuse_start_and_resume_for_each_active_feature(self):
        from src.ui.shell import actions

        with (
            mock.patch.object(actions.data, "busy", return_value=False),
            mock.patch.object(sidecar_client, "is_busy", return_value=True),
            mock.patch.object(sidecar_client, "active_feature") as active,
            mock.patch.object(actions, "_warn") as warn,
            mock.patch.object(actions, "show_minimized_game") as show,
        ):
            window = object()
            self.assertFalse(actions.can_start())
            for feature, title in sidecar_client.FEATURE_TITLES.items():
                active.return_value = feature
                for enabled in (False, True):
                    with self.subTest(feature=feature, enabled=enabled):
                        task = SimpleNamespace(
                            name="每日跑商", enabled=enabled, paused=enabled, unpause=mock.Mock()
                        )
                        self.assertFalse(actions.start(task, window))
                        warn.assert_called_with(
                            window, f"「{title}」正在运行，请先停止后再启动其他任务"
                        )
                        task.unpause.assert_not_called()
            show.assert_not_called()


if __name__ == "__main__":
    unittest.main()
