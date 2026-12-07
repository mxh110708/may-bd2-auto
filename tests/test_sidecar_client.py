"""Exercise the sidecar protocol without running .NET or opening the game."""

from __future__ import annotations

import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from src.utils import plugin_manager, sidecar_client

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

def send(kind, **fields):
    print(json.dumps(dict(type=kind, **fields), ensure_ascii=False), flush=True)

send('ready', version='1.0.0', features=['soul'], status=status, settings=settings, running=running)
for line in sys.stdin:
    request = json.loads(line)
    cmd, request_id = request['cmd'], request['id']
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
        paused, stderr_received, exit_received = (
            threading.Event(),
            threading.Event(),
            threading.Event(),
        )

        def status(event):
            events.append(event)
            if event["status"]["state"] == "paused":
                paused.set()

        def log(level, message):
            logs.append((level, message))
            if level == "warn":
                stderr_received.set()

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
        self.assertTrue(stderr_received.wait(5))
        self.assertIn(("info", "开始求解"), logs)
        self.assertIn(("warn", "标准错误日志"), logs)
        with self.assertRaisesRegex(RuntimeError, "未知命令"):
            client.send_command("unknown")
        self.assertTrue(client.pause_soul()["ok"])
        self.assertTrue(paused.wait(5))
        self.assertFalse(sidecar_client.is_busy())
        client.shutdown()
        self.assertFalse(client.is_process_alive())
        self.assertTrue(exit_received.wait(5))
        self.assertEqual([0], exits)
        self.assertEqual(["未知命令"], errors)
        self.assertEqual("soul.state", client.get_state(auto_start=True)["type"])
        self.assertTrue(client.is_process_alive())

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

    def test_actions_refuse_start_and_resume_while_soul_runs(self):
        from src.ui.shell import actions

        with (
            mock.patch.object(actions.data, "busy", return_value=False),
            mock.patch.object(sidecar_client, "is_busy", return_value=True),
            mock.patch.object(actions, "_warn") as warn,
            mock.patch.object(actions, "show_minimized_game") as show,
        ):
            window = object()
            self.assertFalse(actions.can_start())
            for enabled in (False, True):
                task = SimpleNamespace(
                    name="每日跑商", enabled=enabled, paused=enabled, unpause=mock.Mock()
                )
                self.assertFalse(actions.start(task, window))
                warn.assert_called_with(window, "「魂之盘」正在运行，请先暂停后再启动其他任务")
                task.unpause.assert_not_called()
            show.assert_not_called()


if __name__ == "__main__":
    unittest.main()
