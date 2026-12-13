import contextlib
import inspect
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import cv2
import numpy as np
from ok.task.exceptions import FinishedException, TaskDisabledException

from src.tasks.BaseBD2Task import PlayerSteppedIn
from src.tasks.DailyTask import DailyTask
from src.tasks.trigger.AutoLoginTask import (
    BROWNDUSTX_TEMPLATE,
    CONFIRM_TEMPLATE,
    AutoLoginTask,
)
from src.utils import task_vision, template_resolution
from src.utils.home_confirmation import HOME_GACHA_OCR_RELATIVE_ROI
from src.utils.image_utils import crop_relative
from src.utils.vision_models import MatchResult, TemplateSpec

TASK_CASES = (
    ("daily", DailyTask),
    ("auto_login", AutoLoginTask),
)


def _spec(name: str, file_name: str | None = None) -> TemplateSpec:
    return TemplateSpec(
        name=name,
        file_name=f"synth/{file_name or name}.png",
        threshold=0.8,
        relative_roi=(0.0, 0.0, 1.0, 1.0),
    )


def _pattern_frame(
    seed: int,
    frame_hw: tuple[int, int],
    patch_hw: tuple[int, int],
    pos_xy: tuple[int, int],
) -> tuple[np.ndarray, np.ndarray]:
    rng = np.random.default_rng(seed)
    frame = rng.integers(15, 46, size=frame_hw, dtype=np.uint8)
    patch = rng.integers(0, 256, size=patch_hw, dtype=np.uint8)
    x, y = pos_xy
    ph, pw = patch_hw
    frame[y : y + ph, x : x + pw] = patch
    return frame, patch


class DailyLoginVisionTest(unittest.TestCase):
    def _make_task(self, task_cls, overrides: dict | None = None):
        task = task_cls(SimpleNamespace(scene=None), None)
        task.config = dict(task.default_config)
        if overrides:
            task.config.update(overrides)
        info_mock = self.enterContext(mock.patch.object(task, "info_set"))
        warn_mock = self.enterContext(mock.patch.object(task, "log_warning"))
        return task, info_mock, warn_mock

    def test_min_size_8x8_boundary_rejects_7x7(self):
        frame, patch_8 = _pattern_frame(20261213, (60, 80), (8, 8), (35, 25))
        patch_7 = patch_8[:7, :7].copy()
        spec_8 = _spec("min_8x8")
        spec_7 = _spec("min_7x7")
        images = {"min_8x8.png": patch_8, "min_7x7.png": patch_7}

        self.enterContext(
            mock.patch.object(
                task_vision.image_io,
                "read",
                side_effect=lambda path, _flags=None: images[Path(path).name].copy(),
            )
        )
        self.enterContext(
            mock.patch.object(template_resolution, "offline_template_scale", return_value=1.0)
        )

        for label, task_cls in TASK_CASES:
            with self.subTest(task=label):
                task, _info, _warn = self._make_task(task_cls)
                hit = task._match(frame, spec_8)
                self.assertGreaterEqual(hit.score, 0.99)
                self.assertEqual(hit.position, (35, 25))
                self.assertEqual(hit.size, (8, 8))
                self.assertTrue(task._passes(hit, spec_8))

                # Counterexample: shrinking the same embedded pattern to 7x7 rejects it.
                miss = task._match(frame, spec_7)
                self.assertEqual(miss, MatchResult(-1.0, (0, 0), (0, 0)))
                self.assertFalse(task._passes(miss, spec_7))

    def test_template_gray_mask_single_read_and_cache_isolation(self):
        rng = np.random.default_rng(7788)
        bgra = np.zeros((12, 12, 4), dtype=np.uint8)
        bgra[2:10, 2:10, :3] = rng.integers(30, 230, size=(8, 8, 3), dtype=np.uint8)
        bgra[2:10, 2:10, 3] = 255
        frame = rng.integers(10, 40, size=(60, 80, 3), dtype=np.uint8)
        frame[20:28, 30:38] = bgra[2:10, 2:10, :3]
        spec = _spec("masked_tpl", "masked")

        self.enterContext(
            mock.patch.object(template_resolution, "offline_template_scale", return_value=1.0)
        )

        for label, task_cls in TASK_CASES:
            with self.subTest(load_order=label):
                with mock.patch.object(task_vision.image_io, "read", return_value=bgra) as read:
                    task_gray_first, _, _ = self._make_task(task_cls)
                    gray1 = task_gray_first._load_template(spec)
                    self.assertEqual(read.call_count, 1)
                    mask1 = task_gray_first._load_template_mask(spec)
                    self.assertEqual(read.call_count, 1)
                    hit1 = task_gray_first._match(frame, spec)
                    self.assertEqual(read.call_count, 1)

                self.assertEqual(gray1.ndim, 2)
                self.assertIsNotNone(mask1)
                self.assertEqual(mask1.shape, gray1.shape)
                self.assertTrue(np.any(mask1 == 0))
                self.assertTrue(np.any(mask1 == 255))
                self.assertGreaterEqual(hit1.score, 0.99)
                self.assertEqual(hit1.position, (28, 18))

                with mock.patch.object(task_vision.image_io, "read", return_value=bgra) as read:
                    task_mask_first, _, _ = self._make_task(task_cls)
                    mask2 = task_mask_first._load_template_mask(spec)
                    self.assertEqual(read.call_count, 1)
                    gray2 = task_mask_first._load_template(spec)
                    self.assertEqual(read.call_count, 1)
                    hit2 = task_mask_first._match(frame, spec)
                    self.assertEqual(read.call_count, 1)

                self.assertTrue(np.array_equal(gray2, gray1))
                self.assertTrue(np.array_equal(mask2, mask1))
                self.assertGreaterEqual(hit2.score, 0.99)
                self.assertEqual(hit2.position, (28, 18))

        shared_frame, pat_a = _pattern_frame(111, (60, 80), (8, 8), (10, 12))
        pat_b = np.random.default_rng(222).integers(0, 256, size=(8, 8), dtype=np.uint8)
        shared_frame[34:42, 48:56] = pat_b
        spec_a = _spec("shared_tpl", "a")
        spec_b = _spec("shared_tpl", "b")
        by_name = {"a.png": pat_a, "b.png": pat_b}

        for pair_name, first_cls, second_cls in (
            ("daily_then_login", DailyTask, AutoLoginTask),
            ("login_then_daily", AutoLoginTask, DailyTask),
            ("daily_instances", DailyTask, DailyTask),
            ("login_instances", AutoLoginTask, AutoLoginTask),
        ):
            with self.subTest(isolation=pair_name):
                reads: list[str] = []

                def read_ab(path, _flags=None):
                    name = Path(path).name
                    reads.append(name)
                    return by_name[name].copy()

                with mock.patch.object(task_vision.image_io, "read", side_effect=read_ab):
                    first, _, _ = self._make_task(first_cls)
                    second, _, _ = self._make_task(second_cls)
                    res1 = first._match(shared_frame, spec_a)
                    res2 = second._match(shared_frame, spec_b)
                    res1_again = first._match(shared_frame, spec_a)

                self.assertEqual(res1.position, (10, 12))
                self.assertEqual(res2.position, (48, 34))
                self.assertEqual(res1_again.position, (10, 12))
                self.assertEqual(reads, ["a.png", "b.png"])

    def test_match_best_highest_tie_and_all_invalid(self):
        frame = np.zeros((40, 60), dtype=np.uint8)
        specs = tuple(_spec(name) for name in ("cand_a", "cand_b", "cand_c"))
        scenarios = (
            ((0.62, 0.91, 0.84), 1),
            ((0.71, 0.80, 0.95), 2),
            ((0.70, 0.88, 0.88), 1),
            ((0.88, 0.88, 0.60), 0),
            ((-1.0, -1.0, -1.0), 0),
        )
        for label, task_cls in TASK_CASES:
            for scores, winner in scenarios:
                with self.subTest(task=label, scores=scores):
                    task, _, _ = self._make_task(task_cls)
                    results = {
                        spec: MatchResult(score, (2 * i + 1, 2 * i + 2), (8, 8))
                        if score >= 0
                        else MatchResult(-1.0, (0, 0), (0, 0))
                        for i, (spec, score) in enumerate(zip(specs, scores, strict=True))
                    }
                    with mock.patch.object(
                        task, "_match", side_effect=lambda _, spec: results[spec]
                    ):
                        best, best_spec = task._match_best(frame, specs)
                    self.assertEqual(best, results[specs[winner]])
                    self.assertIs(best_spec, specs[winner])

    def test_auto_login_strict_pixel_threshold_and_browndustx_fallback(self):
        task, _, _ = self._make_task(AutoLoginTask)

        res_pixel_85 = MatchResult(0.90, (10, 20), (40, 20), pixel_score=0.85)
        res_pixel_86 = MatchResult(0.90, (10, 20), (40, 20), pixel_score=0.86)

        self.assertTrue(task._passes(res_pixel_85, CONFIRM_TEMPLATE))
        self.assertFalse(task._passes_strict(res_pixel_85, CONFIRM_TEMPLATE))
        self.assertTrue(task._passes(res_pixel_86, CONFIRM_TEMPLATE))
        self.assertTrue(task._passes_strict(res_pixel_86, CONFIRM_TEMPLATE))

        # Updating pixel threshold takes effect immediately.
        task.config["BrownDustX Confirm 像素阈值"] = 0.84
        self.assertTrue(task._passes_strict(res_pixel_85, CONFIRM_TEMPLATE))

        task.config["BrownDustX Confirm 像素阈值"] = 0.90
        self.assertFalse(task._passes_strict(res_pixel_86, CONFIRM_TEMPLATE))
        self.assertTrue(task._passes(res_pixel_86, CONFIRM_TEMPLATE))

        # Counterexample: low match score is still rejected even with high pixel score.
        low_match = MatchResult(0.81, (10, 20), (40, 20), pixel_score=0.99)
        self.assertFalse(task._passes(low_match, CONFIRM_TEMPLATE))
        self.assertFalse(task._passes_strict(low_match, CONFIRM_TEMPLATE))

        task.config["BrownDustX Confirm 阈值"] = 0.92
        high_pixel_below_match = MatchResult(0.90, (10, 20), (40, 20), pixel_score=0.99)
        self.assertFalse(task._passes(high_pixel_below_match, CONFIRM_TEMPLATE))
        self.assertFalse(task._passes_strict(high_pixel_below_match, CONFIRM_TEMPLATE))

        # Distinguish _is_browndustx_present dedicated pixel fallback from _passes_strict.
        low_score_high_pixel = MatchResult(0.50, (10, 20), (40, 20), pixel_score=0.86)
        self.assertFalse(task._passes(low_score_high_pixel, BROWNDUSTX_TEMPLATE))
        self.assertFalse(task._passes_strict(low_score_high_pixel, BROWNDUSTX_TEMPLATE))
        self.assertTrue(task._is_browndustx_present(low_score_high_pixel))

        low_both = MatchResult(0.50, (10, 20), (40, 20), pixel_score=0.85)
        self.assertFalse(task._is_browndustx_present(low_both))
        task.config["BrownDustX 像素阈值"] = 0.84
        self.assertTrue(task._is_browndustx_present(low_both))

        task.config["BrownDustX 像素阈值"] = 0.86
        high_score_low_pixel = MatchResult(0.90, (10, 20), (40, 20), pixel_score=0.85)
        self.assertTrue(task._passes(high_score_low_pixel, BROWNDUSTX_TEMPLATE))
        self.assertFalse(task._passes_strict(high_score_low_pixel, BROWNDUSTX_TEMPLATE))
        self.assertFalse(task._is_browndustx_present(high_score_low_pixel))

    def test_home_gacha_ocr_fallback_reread_thresholds_stop_and_log_source(self):
        rng = np.random.default_rng(20261214)
        frame = rng.integers(0, 256, size=(180, 320, 3), dtype=np.uint8)
        expected_x1 = crop_relative(frame, HOME_GACHA_OCR_RELATIVE_ROI)
        self.assertGreater(expected_x1.size, 0)
        expected_x2 = cv2.resize(expected_x1, None, fx=2.0, fy=2.0, interpolation=cv2.INTER_CUBIC)
        expected_x3 = cv2.resize(expected_x1, None, fx=3.0, fy=3.0, interpolation=cv2.INTER_CUBIC)

        # 1. AutoLoginTask x1 hit: stops immediately, reread=True only at 1x, no target in name.
        with self.subTest(case="login_x1_hit"):
            login, info, _ = self._make_task(AutoLoginTask)
            ocr = self.enterContext(
                mock.patch.object(login, "ocr", return_value=[SimpleNamespace(name="抽抽乐")])
            )
            self.assertEqual(login._home_gacha_ocr_text(frame), "抽抽乐")
            self.assertEqual(ocr.call_count, 1)
            kw = ocr.call_args.kwargs
            self.assertEqual(kw["name"], "主页确认 x1")
            self.assertNotIn("抽抽乐", kw["name"])
            self.assertIs(kw["reread"], True)
            self.assertIs(kw["log"], False)
            self.assertEqual(kw["target_height"], 0)
            self.assertTrue(np.array_equal(kw["frame"], expected_x1))
            info.assert_called_once_with("主页确认 OCR 尝试", "采用x1; x1=抽抽乐")

        # 2. AutoLoginTask x2 hit: stops before x3, reread=[True, False], 2x cubic upscale.
        with self.subTest(case="login_x2_hit"):
            login, info, _ = self._make_task(AutoLoginTask)
            ocr = self.enterContext(
                mock.patch.object(
                    login,
                    "ocr",
                    side_effect=[
                        [SimpleNamespace(name="杂字")],
                        [SimpleNamespace(name="抽抽乐")],
                        [SimpleNamespace(name="不应调用")],
                    ],
                )
            )
            self.assertEqual(login._home_gacha_ocr_text(frame), "抽抽乐")
            self.assertEqual(ocr.call_count, 2)
            names = [c.kwargs["name"] for c in ocr.call_args_list]
            rereads = [c.kwargs["reread"] for c in ocr.call_args_list]
            self.assertEqual(names, ["主页确认 x1", "主页确认 x2"])
            self.assertEqual(rereads, [True, False])
            for name in names:
                self.assertNotIn("抽抽乐", name)
            self.assertTrue(np.array_equal(ocr.call_args_list[1].kwargs["frame"], expected_x2))
            info.assert_called_once_with("主页确认 OCR 尝试", "采用x2; x1=杂字, x2=抽抽乐")

        # 3. AutoLoginTask x3 hit after ordinary x2 error: x1 -> x2 -> x3, error key clean.
        with self.subTest(case="login_x3_after_error"):
            login, info, _ = self._make_task(AutoLoginTask)
            ocr = self.enterContext(
                mock.patch.object(
                    login,
                    "ocr",
                    side_effect=[
                        [],
                        RuntimeError("ocr err"),
                        [SimpleNamespace(name="抽抽乐")],
                    ],
                )
            )
            self.assertEqual(login._home_gacha_ocr_text(frame), "抽抽乐")
            self.assertEqual(ocr.call_count, 3)
            names = [c.kwargs["name"] for c in ocr.call_args_list]
            rereads = [c.kwargs["reread"] for c in ocr.call_args_list]
            self.assertEqual(names, ["主页确认 x1", "主页确认 x2", "主页确认 x3"])
            self.assertEqual(rereads, [True, False, False])
            self.assertTrue(np.array_equal(ocr.call_args_list[2].kwargs["frame"], expected_x3))
            self.assertEqual(
                info.call_args_list,
                [
                    mock.call("主页确认 x2 OCR 错误", "ocr err"),
                    mock.call("主页确认 OCR 尝试", "采用x3; x1=-, x2=-, x3=抽抽乐"),
                ],
            )
            for key in [c.args[0] for c in info.call_args_list] + names:
                self.assertNotIn("抽抽乐", key)

        # 4. AutoLoginTask miss across x1, x2, x3: returns first non-empty text.
        with self.subTest(case="login_all_miss"):
            login, info, _ = self._make_task(AutoLoginTask)
            ocr = self.enterContext(
                mock.patch.object(
                    login,
                    "ocr",
                    side_effect=[
                        [SimpleNamespace(name="其他文字")],
                        [],
                        [SimpleNamespace(name="仍非目标")],
                    ],
                )
            )
            self.assertEqual(login._home_gacha_ocr_text(frame), "其他文字")
            self.assertEqual(
                [c.kwargs["name"] for c in ocr.call_args_list],
                ["主页确认 x1", "主页确认 x2", "主页确认 x3"],
            )
            self.assertEqual([c.kwargs["reread"] for c in ocr.call_args_list], [True, False, False])
            info.assert_called_once_with(
                "主页确认 OCR 尝试", "未命中; x1=其他文字, x2=-, x3=仍非目标"
            )

    def test_stop_propagates_during_each_ocr_attempt(self):
        frame = np.zeros((180, 320, 3), dtype=np.uint8)
        stop_exceptions = (
            ("stop", TaskDisabledException("stop")),
            ("finish", FinishedException("done")),
            ("takeover", PlayerSteppedIn("player took over")),
        )
        for exc_name, exc in stop_exceptions:
            for stage, effects in (("x1", [exc]), ("x2", [[], exc]), ("x3", [[], [], exc])):
                with self.subTest(stop_login=exc_name, stage=stage):
                    login, info, _ = self._make_task(AutoLoginTask)
                    ocr = self.enterContext(mock.patch.object(login, "ocr", side_effect=effects))
                    with self.assertRaises(type(exc)) as ctx:
                        login._home_gacha_ocr_text(frame)
                    self.assertIs(ctx.exception, exc)
                    self.assertEqual(ocr.call_count, len(effects))
                    info.assert_not_called()

        for exc_name, exc in stop_exceptions:
            with self.subTest(stop_daily=exc_name):
                daily, info, _ = self._make_task(DailyTask)
                self.enterContext(mock.patch.object(daily, "ocr", side_effect=exc))
                with self.assertRaises(type(exc)) as ctx:
                    daily._ocr_text(frame, name="公会页")
                self.assertIs(ctx.exception, exc)
                info.assert_not_called()

    def test_daily_and_login_thresholds_and_home_read_names(self):
        frame = np.zeros((180, 320, 3), dtype=np.uint8)
        shared_cfg = {"日常 OCR 阈值": 0.37, "主页 OCR 阈值": 0.61}
        daily, _, _ = self._make_task(DailyTask, shared_cfg)
        login, _, _ = self._make_task(AutoLoginTask, shared_cfg)

        daily_ocr = self.enterContext(
            mock.patch.object(daily, "ocr", autospec=True, return_value=[])
        )
        login_ocr = self.enterContext(
            mock.patch.object(login, "ocr", return_value=[SimpleNamespace(name="抽抽乐")])
        )

        daily._ocr_text(frame, name="公会页")
        self.assertEqual(daily_ocr.call_args.kwargs["threshold"], 0.37)

        # Counterexample: changing 主页 OCR 阈值 does not affect DailyTask.
        daily.config["主页 OCR 阈值"] = 0.93
        daily._ocr_text(frame, name="公会页")
        self.assertEqual(daily_ocr.call_args.kwargs["threshold"], 0.37)

        daily.config["日常 OCR 阈值"] = 0.49
        daily._ocr_text(frame, name="公会页")
        self.assertEqual(daily_ocr.call_args.kwargs["threshold"], 0.49)

        daily.config.pop("日常 OCR 阈值")
        daily._ocr_text(frame, name="公会页")
        self.assertEqual(daily_ocr.call_args.kwargs["threshold"], 0.2)

        # DailyTask home confirmation uses 日常 OCR 阈值, stops on hit, reread only at 1x.
        daily.config["日常 OCR 阈值"] = 0.37
        daily_ocr.reset_mock()
        daily_ocr.side_effect = [
            [SimpleNamespace(name="我的小屋 格鲁TALK")],
            [],
            [SimpleNamespace(name="抽抽乐")],
            [SimpleNamespace(name="不应调用")],
        ]
        daily._home_confirmation_signals(frame, "公会签到 主页确认")
        self.assertEqual(daily_ocr.call_count, 3)
        daily_names = [c.kwargs["name"] for c in daily_ocr.call_args_list]
        self.assertEqual(
            daily_names,
            ["公会签到 主页确认 左列", "公会签到 主页确认 x1", "公会签到 主页确认 x2"],
        )
        self.assertEqual(
            [c.kwargs["reread"] for c in daily_ocr.call_args_list[1:]],
            [True, False],
        )
        self.assertTrue(all(c.kwargs["threshold"] == 0.37 for c in daily_ocr.call_args_list))
        for name in daily_names:
            self.assertNotIn("抽抽乐", name)

        # AutoLoginTask uses 主页 OCR 阈值; changing 日常 OCR 阈值 has no effect.
        login._home_gacha_ocr_text(frame)
        self.assertEqual(login_ocr.call_args.kwargs["threshold"], 0.61)

        login.config["日常 OCR 阈值"] = 0.95
        login._home_gacha_ocr_text(frame)
        self.assertEqual(login_ocr.call_args.kwargs["threshold"], 0.61)

        login.config["主页 OCR 阈值"] = 0.55
        login._home_gacha_ocr_text(frame)
        self.assertEqual(login_ocr.call_args.kwargs["threshold"], 0.55)

        login.config.pop("主页 OCR 阈值")
        login._home_gacha_ocr_text(frame)
        self.assertEqual(login_ocr.call_args.kwargs["threshold"], 0.2)

    def test_match_error_cooldown_expiry_and_task_isolation(self):
        frame, patch = _pattern_frame(555, (60, 80), (8, 8), (30, 22))
        spec_err = _spec("err_tpl", "ok")
        spec_ok = _spec("ok_tpl", "ok")
        empty = MatchResult(-1.0, (0, 0), (0, 0))

        self.enterContext(
            mock.patch.object(
                task_vision.image_io, "read", side_effect=lambda _p, _f=None: patch.copy()
            )
        )
        self.enterContext(
            mock.patch.object(template_resolution, "offline_template_scale", return_value=1.0)
        )

        orig_match_template = task_vision.match_template

        for exc_name, exc in (("memory", MemoryError("oom")), ("cv2", cv2.error("cv oom"))):
            for order_name, failing_cls, healthy_cls in (
                ("daily_fails", DailyTask, AutoLoginTask),
                ("login_fails", AutoLoginTask, DailyTask),
            ):
                with self.subTest(error=exc_name, order=order_name):
                    failing, fail_info, fail_warn = self._make_task(failing_cls)
                    sibling, sib_info, sib_warn = self._make_task(failing_cls)
                    healthy, ok_info, ok_warn = self._make_task(healthy_cls)

                    now = [10.0]
                    modules = {
                        inspect.getmodule(type(failing)._match),
                        inspect.getmodule(type(healthy)._match),
                    }
                    # Call order: 1 fail, 2 healthy, 3 sibling, 4 recover, 5 fail again, 6 recover.
                    outcomes = iter((exc, None, None, None, exc, None))

                    def match_with_failures(*args, _it=outcomes, **kwargs):
                        failure = next(_it)
                        if failure is not None:
                            raise failure
                        return orig_match_template(*args, **kwargs)

                    with contextlib.ExitStack() as stack:
                        for module in modules:
                            stack.enter_context(
                                mock.patch.object(module, "monotonic", side_effect=lambda: now[0])
                            )
                        matcher = stack.enter_context(
                            mock.patch.object(
                                task_vision, "match_template", side_effect=match_with_failures
                            )
                        )

                        # t=10.0: enters 2s cooldown, sets status and warns once.
                        self.assertEqual(failing._match(frame, spec_err), empty)
                        self.assertEqual(matcher.call_count, 1)
                        fail_info.assert_called_once_with(
                            "匹配错误", "图像匹配内存不足，暂停识别2秒：err_tpl"
                        )
                        self.assertEqual(fail_warn.call_count, 1)
                        self.assertTrue(fail_warn.call_args.kwargs.get("notify"))

                        # t=11.999: failing is paused; other task and sibling instance still match.
                        now[0] = 11.999
                        self.assertEqual(failing._match(frame, spec_err), empty)
                        self.assertEqual(matcher.call_count, 1)

                        r_other = healthy._match(frame, spec_ok)
                        self.assertEqual(matcher.call_count, 2)
                        self.assertGreaterEqual(r_other.score, 0.99)
                        self.assertEqual(r_other.position, (30, 22))
                        ok_info.assert_not_called()
                        ok_warn.assert_not_called()

                        r_sibling = sibling._match(frame, spec_ok)
                        self.assertEqual(matcher.call_count, 3)
                        self.assertGreaterEqual(r_sibling.score, 0.99)
                        self.assertEqual(r_sibling.position, (30, 22))
                        sib_info.assert_not_called()
                        sib_warn.assert_not_called()

                        # t=12.0: exact cooldown expiry -> resumes and matches.
                        now[0] = 12.0
                        r_recovered = failing._match(frame, spec_err)
                        self.assertEqual(matcher.call_count, 4)
                        self.assertGreaterEqual(r_recovered.score, 0.99)
                        self.assertEqual(r_recovered.position, (30, 22))

                        # t=12.5: repeat error on same template updates info, dedups warning.
                        now[0] = 12.5
                        self.assertEqual(failing._match(frame, spec_err), empty)
                        self.assertEqual(matcher.call_count, 5)
                        self.assertEqual(fail_info.call_count, 2)
                        self.assertEqual(fail_warn.call_count, 1)

                        # t=14.499: paused again; t=14.5: exact expiry recovers.
                        now[0] = 14.499
                        self.assertEqual(failing._match(frame, spec_err), empty)
                        self.assertEqual(matcher.call_count, 5)

                        now[0] = 14.5
                        r_recovered_2 = failing._match(frame, spec_err)
                        self.assertEqual(matcher.call_count, 6)
                        self.assertGreaterEqual(r_recovered_2.score, 0.99)
                        self.assertEqual(r_recovered_2.position, (30, 22))


if __name__ == "__main__":
    unittest.main()
