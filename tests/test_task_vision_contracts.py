import inspect
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import cv2
import numpy as np
from ok.task.exceptions import FinishedException, TaskDisabledException

from src.tasks.BaseBD2Task import PlayerSteppedIn
from src.tasks.PVPTask import PVPTask
from src.tasks.SquareGoddessTask import QUICK_SWITCH_TEMPLATE, SquareGoddessTask
from src.utils import task_vision, template_resolution
from src.utils.vision_models import MatchResult, TemplateSpec
from tests.helpers.strict_quick_switch import QUICK_PACK_TEMPLATE

TASK_CASES = (
    ("pvp", PVPTask, "PVP OCR 阈值", "广场 OCR 阈值", 0.31),
    ("square", SquareGoddessTask, "广场 OCR 阈值", "PVP OCR 阈值", 0.67),
)


def _spec(name, filename=None):
    return TemplateSpec(
        name=name,
        file_name=f"synth/{filename or name}.png",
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


class TaskVisionContractTest(unittest.TestCase):
    def _make_task(self, task_cls, config: dict | None = None):
        task = task_cls(SimpleNamespace(scene=None), None)
        task.config = dict(task.default_config) if config is None else dict(config)
        info_mock = self.enterContext(mock.patch.object(task, "info_set"))
        warn_mock = self.enterContext(mock.patch.object(task, "log_warning"))
        return task, info_mock, warn_mock

    def test_ocr_threshold_isolation_crop_scale_and_reread(self):
        rng = np.random.default_rng(20261213)
        frame = rng.integers(0, 256, size=(540, 960, 3), dtype=np.uint8)
        roi = (100, 80, 120, 60)
        expected_crop = frame[40:70, 50:110]
        expected_scaled_crop = cv2.resize(
            expected_crop, None, fx=2.0, fy=2.0, interpolation=cv2.INTER_CUBIC
        )
        expected_scaled_full = cv2.resize(
            frame, None, fx=2.0, fy=2.0, interpolation=cv2.INTER_CUBIC
        )

        for label, task_cls, own_key, other_key, own_val in TASK_CASES:
            with self.subTest(task=label):
                task, _info, _warn = self._make_task(
                    task_cls,
                    {"PVP OCR 阈值": 0.31, "广场 OCR 阈值": 0.67},
                )
                ocr = self.enterContext(mock.patch.object(task, "ocr", return_value=[]))

                self.assertEqual(task._ocr_boxes(frame, name="区域读取", roi=roi), [])
                first = ocr.call_args.kwargs
                self.assertEqual(first["threshold"], own_val)
                self.assertEqual(first["name"], "区域读取")
                self.assertEqual(first["target_height"], 0)
                self.assertIs(first["log"], False)
                self.assertIs(first["reread"], True)
                self.assertTrue(np.array_equal(first["frame"], expected_crop))

                # Counterexample: changing only the other task's threshold key has no effect.
                task.config[other_key] = 0.91
                task._ocr_boxes(frame, name="他键无关", roi=roi)
                self.assertEqual(ocr.call_args.kwargs["threshold"], own_val)

                # Updating the task's own key takes effect on the next read.
                task.config[own_key] = 0.52
                task._ocr_boxes(frame, name="更新阈值", roi=roi)
                self.assertEqual(ocr.call_args.kwargs["threshold"], 0.52)

                # Missing own key falls back to 0.2.
                task.config.pop(own_key)
                task._ocr_boxes(frame, name="默认阈值", roi=roi)
                self.assertEqual(ocr.call_args.kwargs["threshold"], 0.2)

                # Explicit 2x cubic upscale disables reread and matches pixel-for-pixel.
                task._ocr_boxes(frame, name="放大读取", roi=roi, ocr_scale=2.0)
                scaled = ocr.call_args.kwargs
                self.assertEqual(scaled["name"], "放大读取")
                self.assertEqual(scaled["target_height"], 0)
                self.assertIs(scaled["log"], False)
                self.assertIs(scaled["reread"], False)
                self.assertTrue(np.array_equal(scaled["frame"], expected_scaled_crop))

                # Full frame (roi=None) at 1x and 2x.
                task._ocr_boxes(frame, name="全图原寸", roi=None, ocr_scale=1.0)
                self.assertIs(ocr.call_args.kwargs["reread"], True)
                self.assertTrue(np.array_equal(ocr.call_args.kwargs["frame"], frame))

                task._ocr_boxes(frame, name="全图放大", roi=None, ocr_scale=2.0)
                self.assertIs(ocr.call_args.kwargs["reread"], False)
                self.assertTrue(np.array_equal(ocr.call_args.kwargs["frame"], expected_scaled_full))
                self.assertEqual(ocr.call_count, 7)

    def test_ocr_entries_text_confidence_and_normal_error_isolation(self):
        frame = np.zeros((40, 80, 3), dtype=np.uint8)
        boxes = [
            SimpleNamespace(name="", confidence=0.95),
            SimpleNamespace(confidence=0.9),
            SimpleNamespace(name="甲", confidence=83),
            SimpleNamespace(name="乙", confidence=0.7),
            SimpleNamespace(name="丙"),
        ]

        for label, task_cls, *_rest in TASK_CASES:
            with self.subTest(parse=label):
                task, info, _warn = self._make_task(task_cls)
                self.enterContext(mock.patch.object(task, "ocr", return_value=boxes))

                entries = task._ocr_entries(frame, name="词条读取")
                self.assertEqual([text for text, _conf in entries], ["甲", "乙", "丙"])
                self.assertAlmostEqual(entries[0][1], 0.83)
                self.assertAlmostEqual(entries[1][1], 0.7)
                self.assertAlmostEqual(entries[2][1], 1.0)
                self.assertEqual(task._ocr_text(frame, name="拼接读取"), "甲 乙 丙")
                info.assert_not_called()

        for order_name, failing_cls, healthy_cls in (
            ("pvp_fails", PVPTask, SquareGoddessTask),
            ("square_fails", SquareGoddessTask, PVPTask),
        ):
            with self.subTest(isolation=order_name):
                failing, fail_info, fail_warn = self._make_task(failing_cls)
                healthy, ok_info, _ = self._make_task(healthy_cls)
                self.enterContext(
                    mock.patch.object(failing, "ocr", side_effect=RuntimeError("ocr boom"))
                )
                self.enterContext(
                    mock.patch.object(
                        healthy,
                        "ocr",
                        return_value=[SimpleNamespace(name="正常文字", confidence=0.88)],
                    )
                )

                self.assertEqual(failing._ocr_boxes(frame, name="主标题"), [])
                self.assertEqual(failing._ocr_entries(frame, name="副标题"), [])
                self.assertEqual(failing._ocr_text(frame, name="页脚"), "")
                self.assertEqual(
                    fail_info.call_args_list,
                    [
                        mock.call("主标题 OCR 错误", "ocr boom"),
                        mock.call("副标题 OCR 错误", "ocr boom"),
                        mock.call("页脚 OCR 错误", "ocr boom"),
                    ],
                )
                fail_warn.assert_not_called()
                self.assertEqual(healthy._ocr_text(frame, name="对照页"), "正常文字")
                ok_info.assert_not_called()

    def test_ocr_propagates_stop_finish_takeover_and_rejects_invalid_scale(self):
        frame = np.zeros((40, 80, 3), dtype=np.uint8)
        stop_exceptions = (
            ("stop", TaskDisabledException("stop")),
            ("finish", FinishedException("done")),
            ("takeover", PlayerSteppedIn("player took over")),
        )

        for label, task_cls, *_rest in TASK_CASES:
            for exc_name, exc in stop_exceptions:
                with self.subTest(task=label, exc=exc_name):
                    task, info, _warn = self._make_task(task_cls)
                    self.enterContext(mock.patch.object(task, "ocr", side_effect=exc))
                    for method in (task._ocr_boxes, task._ocr_entries, task._ocr_text):
                        with self.assertRaises(type(exc)) as ctx:
                            method(frame, name="中止检查")
                        self.assertIs(ctx.exception, exc)
                    info.assert_not_called()

            for bad_scale in (0, -1.5):
                with self.subTest(task=label, bad_scale=bad_scale):
                    task, info, _warn = self._make_task(task_cls)
                    ocr_mock = self.enterContext(mock.patch.object(task, "ocr"))
                    self.assertEqual(
                        task._ocr_boxes(frame, name="缩放校验", ocr_scale=bad_scale), []
                    )
                    ocr_mock.assert_not_called()
                    info.assert_called_once_with("缩放校验 OCR 错误", "ocr_scale must be positive")

    def test_template_min_size_boundary_and_counterexample(self):
        frame, patch_5 = _pattern_frame(12345, (60, 80), (5, 5), (35, 25))
        patch_4 = patch_5[:4, :4].copy()
        spec_5 = _spec("min_5x5")
        spec_4 = _spec("min_4x4")
        images = {"min_5x5.png": patch_5, "min_4x4.png": patch_4}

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

        for label, task_cls, *_rest in TASK_CASES:
            with self.subTest(task=label):
                task, _info, _warn = self._make_task(task_cls)
                hit = task._match(frame, spec_5)
                self.assertGreaterEqual(hit.score, 0.99)
                self.assertEqual(hit.position, (35, 25))
                self.assertEqual(hit.size, (5, 5))
                self.assertTrue(task._passes(hit, spec_5))

                # Counterexample: shrinking the same embedded pattern from 5x5 to 4x4 rejects it.
                miss = task._match(frame, spec_4)
                self.assertEqual(miss.score, -1.0)
                self.assertEqual(miss.position, (0, 0))
                self.assertEqual(miss.size, (0, 0))
                self.assertFalse(task._passes(miss, spec_4))

    def test_template_load_mask_cache_reuse_and_cross_task_isolation(self):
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

        for label, task_cls, *_rest in TASK_CASES:
            with self.subTest(cache=label):
                with mock.patch.object(task_vision.image_io, "read", return_value=bgra) as read:
                    task1, _, _ = self._make_task(task_cls)
                    task2, _, _ = self._make_task(task_cls)

                    gray1, mask1 = task1._load_template(spec)
                    self.assertEqual(read.call_count, 1)
                    self.assertEqual(gray1.ndim, 2)
                    self.assertIsNotNone(mask1)
                    self.assertEqual(mask1.shape, gray1.shape)
                    self.assertTrue(np.any(mask1 == 0))
                    self.assertTrue(np.any(mask1 == 255))

                    gray1_again, mask1_again = task1._load_template(spec)
                    self.assertIs(gray1_again, gray1)
                    self.assertIs(mask1_again, mask1)
                    hit = task1._match(frame, spec)
                    self.assertGreaterEqual(hit.score, 0.99)
                    self.assertEqual(read.call_count, 1)

                    gray2, mask2 = task2._load_template(spec)
                    self.assertEqual(read.call_count, 2)
                    self.assertIsNot(gray2, gray1)
                    self.assertIsNot(mask2, mask1)

        # Same template name with different patterns must not bleed across tasks in either order.
        shared_frame, pat_a = _pattern_frame(111, (60, 80), (8, 8), (10, 12))
        pat_b = np.random.default_rng(222).integers(0, 256, size=(8, 8), dtype=np.uint8)
        shared_frame[34:42, 48:56] = pat_b
        spec_a = _spec("shared_name", "a")
        spec_b = _spec("shared_name", "b")
        by_name = {"a.png": pat_a, "b.png": pat_b}

        for order_name, first_cls, second_cls in (
            ("pvp_first", PVPTask, SquareGoddessTask),
            ("square_first", SquareGoddessTask, PVPTask),
        ):
            with self.subTest(cross_task=order_name):
                reads: list[str] = []

                def read_ab(path, _flags=None):
                    name = Path(path).name
                    reads.append(name)
                    return by_name[name].copy()

                with mock.patch.object(task_vision.image_io, "read", side_effect=read_ab):
                    first_task, _, _ = self._make_task(first_cls)
                    second_task, _, _ = self._make_task(second_cls)

                    res1 = first_task._match(shared_frame, spec_a)
                    res2 = second_task._match(shared_frame, spec_b)
                    res1_again = first_task._match(shared_frame, spec_a)

                self.assertEqual(res1.position, (10, 12))
                self.assertEqual(res2.position, (48, 34))
                self.assertEqual(res1_again.position, (10, 12))
                self.assertEqual(reads, ["a.png", "b.png"])

    def test_quick_switch_safe_threshold_floor_and_brightness_policy_difference(self):
        pvp, _, _ = self._make_task(PVPTask, {"快速切换按钮阈值": 0.1})
        square, _, _ = self._make_task(SquareGoddessTask, {"快速切换按钮阈值": 0.1})

        # Low config threshold must never bypass minimum_safe_threshold=0.88, pixel=0.85, zncc=0.78.
        for label, task, spec in (
            ("pvp", pvp, QUICK_PACK_TEMPLATE),
            ("square", square, QUICK_SWITCH_TEMPLATE),
        ):
            with self.subTest(floor=label):
                below_floor = MatchResult(
                    0.87, (100, 100), (24, 24), pixel_score=0.95, zncc_score=0.95
                )
                at_floor = MatchResult(
                    0.88, (100, 100), (24, 24), pixel_score=0.85, zncc_score=0.78
                )
                low_pixel = MatchResult(
                    0.95, (100, 100), (24, 24), pixel_score=0.84, zncc_score=0.95
                )
                low_zncc = MatchResult(
                    0.95, (100, 100), (24, 24), pixel_score=0.95, zncc_score=0.77
                )
                self.assertFalse(task._passes(below_floor, spec))
                self.assertTrue(task._passes(at_floor, spec))
                self.assertFalse(task._passes(low_pixel, spec))
                self.assertFalse(task._passes(low_zncc, spec))

        # Synthetic non-green 24x24 BGR template (B=G=R so green_mask keeps every pixel active).
        rng = np.random.default_rng(9001)
        gray_patch = rng.integers(40, 131, size=(24, 24), dtype=np.uint8)
        bgr_template = np.repeat(gray_patch[:, :, None], 3, axis=2)

        # Place inside QUICK_SWITCH_SEARCH_REGIONS[0] = (0.15, 0.85, 0.65, 1.0) of a 400x800 frame.
        normal_frame = np.full((400, 800, 3), 20, dtype=np.uint8)
        normal_frame[352:376, 240:264] = bgr_template

        shifted_patch = np.clip(bgr_template.astype(np.int16) + 60, 0, 255).astype(np.uint8)
        shifted_frame = np.full((400, 800, 3), 80, dtype=np.uint8)
        shifted_frame[352:376, 240:264] = shifted_patch

        self.enterContext(
            mock.patch.object(
                task_vision.image_io, "read", side_effect=lambda _p, _f=None: bgr_template.copy()
            )
        )
        self.enterContext(
            mock.patch.object(template_resolution, "offline_template_scale", return_value=1.0)
        )

        # Unshifted frame: both tasks match and pass.
        pvp_normal = pvp._match(normal_frame, QUICK_PACK_TEMPLATE)
        sq_normal = square._match(normal_frame, QUICK_SWITCH_TEMPLATE)
        self.assertEqual(pvp_normal.position, (240, 352))
        self.assertEqual(sq_normal.position, (240, 352))
        self.assertTrue(pvp._passes(pvp_normal, QUICK_PACK_TEMPLATE))
        self.assertTrue(square._passes(sq_normal, QUICK_SWITCH_TEMPLATE))

        # Brightness-shifted frame: PVP rejects (brightness_tolerant=False), Square passes (True).
        pvp_shifted = pvp._match(shifted_frame, QUICK_PACK_TEMPLATE)
        sq_shifted = square._match(shifted_frame, QUICK_SWITCH_TEMPLATE)
        self.assertEqual(pvp_shifted.score, -1.0)
        self.assertFalse(pvp._passes(pvp_shifted, QUICK_PACK_TEMPLATE))
        self.assertEqual(sq_shifted.position, (240, 352))
        self.assertGreaterEqual(sq_shifted.score, 0.99)
        self.assertGreaterEqual(sq_shifted.pixel_score, 0.99)
        self.assertTrue(square._passes(sq_shifted, QUICK_SWITCH_TEMPLATE))

    def test_missing_template_warning_dedup_retries_and_isolates_tasks(self):
        frame = np.zeros((40, 60), dtype=np.uint8)
        spec_a = TemplateSpec(name="missing_a", file_name="synth/missing_a.png", threshold=0.8)
        spec_b = TemplateSpec(name="missing_b", file_name="synth/missing_b.png", threshold=0.8)

        for order_name, first_cls, second_cls in (
            ("pvp_first", PVPTask, SquareGoddessTask),
            ("square_first", SquareGoddessTask, PVPTask),
        ):
            with self.subTest(order=order_name):
                read_calls: list[str] = []

                def missing_read(path, _flags=None):
                    read_calls.append(Path(path).name)
                    return None

                with mock.patch.object(task_vision.image_io, "read", side_effect=missing_read):
                    first, _, first_warn = self._make_task(first_cls)
                    second, _, second_warn = self._make_task(second_cls)

                    res1 = first._match(frame, spec_a)
                    res2 = first._match(frame, spec_a)
                    self.assertEqual(res1, MatchResult(-1.0, (0, 0), (0, 0)))
                    self.assertEqual(res2, MatchResult(-1.0, (0, 0), (0, 0)))
                    self.assertEqual(read_calls, ["missing_a.png", "missing_a.png"])
                    self.assertEqual(first_warn.call_count, 1)
                    self.assertTrue(first_warn.call_args.kwargs.get("notify"))

                    first._match(frame, spec_b)
                    self.assertEqual(first_warn.call_count, 2)

                    second._match(frame, spec_a)
                    self.assertEqual(second_warn.call_count, 1)
                    self.assertTrue(second_warn.call_args.kwargs.get("notify"))

    def test_match_memory_and_cv_error_cooldown_boundary_dedup_and_isolation(self):
        frame, patch = _pattern_frame(555, (60, 80), (8, 8), (30, 22))
        spec_err = _spec("err_tpl", "ok")
        spec_err_2 = _spec("err_tpl_2", "ok")
        spec_ok = _spec("ok_tpl", "ok")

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
                ("pvp_fails", PVPTask, SquareGoddessTask),
                ("square_fails", SquareGoddessTask, PVPTask),
            ):
                with self.subTest(error=exc_name, order=order_name):
                    failing, fail_info, fail_warn = self._make_task(failing_cls)
                    healthy, ok_info, ok_warn = self._make_task(healthy_cls)

                    module = inspect.getmodule(type(failing)._match)

                    # Inject failures by call order. A cooldown must skip the matcher entirely.
                    outcomes = iter((exc, None, exc, None, exc))

                    def match_with_failures(*args, **kwargs):
                        failure = next(outcomes)
                        if failure is not None:
                            raise failure
                        return orig_match_template(*args, **kwargs)

                    with (
                        mock.patch.object(module, "monotonic", return_value=10.0) as clock,
                        mock.patch.object(
                            task_vision, "match_template", side_effect=match_with_failures
                        ) as matcher,
                    ):
                        # t=10.0: error enters 2s cooldown, updates info and notifies once.
                        r1 = failing._match(frame, spec_err)
                        self.assertEqual(r1, MatchResult(-1.0, (0, 0), (0, 0)))
                        self.assertEqual(matcher.call_count, 1)
                        fail_info.assert_called_once_with(
                            "匹配错误", "图像匹配内存不足，暂停识别2秒：err_tpl"
                        )
                        self.assertEqual(fail_warn.call_count, 1)
                        self.assertTrue(fail_warn.call_args.kwargs.get("notify"))

                        # t=11.999: still paused; healthy task still matches normally.
                        clock.return_value = 11.999
                        r_paused = failing._match(frame, spec_err)
                        self.assertEqual(r_paused, MatchResult(-1.0, (0, 0), (0, 0)))
                        self.assertEqual(matcher.call_count, 1)
                        self.assertEqual(fail_info.call_count, 1)
                        self.assertEqual(fail_warn.call_count, 1)

                        r_other = healthy._match(frame, spec_ok)
                        self.assertEqual(matcher.call_count, 2)
                        self.assertGreaterEqual(r_other.score, 0.99)
                        self.assertEqual(r_other.position, (30, 22))
                        ok_info.assert_not_called()
                        ok_warn.assert_not_called()

                        # t=12.0: cooldown expired; same template error updates info, dedups warn.
                        clock.return_value = 12.0
                        r2 = failing._match(frame, spec_err)
                        self.assertEqual(r2, MatchResult(-1.0, (0, 0), (0, 0)))
                        self.assertEqual(matcher.call_count, 3)
                        self.assertEqual(fail_info.call_count, 2)
                        self.assertEqual(fail_warn.call_count, 1)

                        # t=13.999: renewed cooldown skips matching again.
                        clock.return_value = 13.999
                        self.assertEqual(
                            failing._match(frame, spec_err), MatchResult(-1.0, (0, 0), (0, 0))
                        )
                        self.assertEqual(matcher.call_count, 3)

                        # t=14.0: error cleared -> resumes and matches real template.
                        clock.return_value = 14.0
                        r_recovered = failing._match(frame, spec_err)
                        self.assertEqual(matcher.call_count, 4)
                        self.assertGreaterEqual(r_recovered.score, 0.99)
                        self.assertEqual(r_recovered.position, (30, 22))

                        # t=15.0: a different template name failing triggers a new warning.
                        clock.return_value = 15.0
                        self.assertEqual(
                            failing._match(frame, spec_err_2), MatchResult(-1.0, (0, 0), (0, 0))
                        )
                        self.assertEqual(matcher.call_count, 5)
                        self.assertEqual(fail_info.call_count, 3)
                        self.assertEqual(fail_warn.call_count, 2)


if __name__ == "__main__":
    unittest.main()
