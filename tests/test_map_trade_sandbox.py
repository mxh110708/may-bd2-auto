"""Map-trade sandbox tests (split from test_map_trade.py)."""

import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import cv2
import numpy as np

from src.tasks.map_trade.action_icons import (
    ABSORB_ICON,
    SKILL_GROUP_CENTERS_REFERENCE,
    ActionIconDetector,
    ActionIconState,
    selected_skill_group,
)
from src.tasks.map_trade.card_status import (
    SUPPRESS_COMPLETED_TEMPLATE,
    SUPPRESS_PENDING_TEMPLATE,
)
from src.tasks.map_trade.models import (
    MatchResult,
)
from src.tasks.map_trade.navigator import (
    SANDBOX_TEMPLATES,
    STORY_BADGE_ENCODED_MIN_MARGIN,
    STORY_BADGE_ENCODED_OCR_MARGIN,
    STORY_BADGE_ENCODED_PIXEL_SCORE,
    STORY_BADGE_ENCODED_TEMPLATE_SCORE,
    STORY_BADGE_ENCODED_ZNCC_SCORE,
    STORY_BADGE_MIN_MARGIN,
    STORY_BADGE_NATIVE_RUNNER_MAX_GAP,
    STORY_BADGE_OCR_MIN_CONFIDENCE,
    STORY_BADGE_PIXEL_SCORE,
    STORY_BADGE_TEMPLATE_SCORE,
    Navigator,
    StoryBadgeCandidate,
    StoryBadgeDetection,
)

ROOT = Path(__file__).resolve().parents[1]


class FieldSignalsTest(unittest.TestCase):
    def test_story_card_state_templates_are_packaged_with_alpha_masks(self):
        template_root = ROOT / "recognition-assets" / "template-assets"
        expected_shapes = {
            "image/green/StoryAbsorbAvailableGE.png": (29, 29, 4),
            "image/green/StoryAbsorbCompletedGE.png": (29, 31, 4),
            "image/green/StorySuppressAvailableGE.png": (28, 28, 4),
            "image/green/StorySuppressCompletedGE.png": (28, 28, 4),
        }

        for file_name, expected_shape in expected_shapes.items():
            with self.subTest(file_name=file_name):
                template = cv2.imread(
                    str(template_root / file_name),
                    cv2.IMREAD_UNCHANGED,
                )
                self.assertIsNotNone(template)
                self.assertEqual(expected_shape, template.shape)
                self.assertGreater(np.count_nonzero(template[:, :, 3] == 0), 0)
                self.assertGreater(np.count_nonzero(template[:, :, 3] == 255), 0)
        suppress_pending = cv2.imread(
            str(template_root / SUPPRESS_PENDING_TEMPLATE.file_name),
            cv2.IMREAD_UNCHANGED,
        )
        suppress_completed = cv2.imread(
            str(template_root / SUPPRESS_COMPLETED_TEMPLATE.file_name),
            cv2.IMREAD_UNCHANGED,
        )
        self.assertEqual(0, suppress_pending[-1, -1, 3])
        self.assertEqual(255, suppress_completed[-1, -1, 3])

    def test_sandbox_skill_slot_templates_are_packaged_with_alpha_masks(self):
        template_root = ROOT / "recognition-assets" / "template-assets"
        expected_shapes = {
            "image/green/SandboxSkillSlot1AvailableGE.png": (44, 44, 4),
            "image/green/SandboxSkillSlot2UsedGE.png": (44, 44, 4),
            "image/green/SandboxSkillSlot1UsedGE.png": (44, 44, 4),
            "image/green/SandboxSkillSlot2AvailableGE.png": (45, 45, 4),
        }

        for file_name, expected_shape in expected_shapes.items():
            with self.subTest(file_name=file_name):
                template = cv2.imread(
                    str(template_root / file_name),
                    cv2.IMREAD_UNCHANGED,
                )
                self.assertIsNotNone(template)
                self.assertEqual(expected_shape, template.shape)
                self.assertGreater(np.count_nonzero(template[:, :, 3] == 0), 0)
                self.assertGreater(np.count_nonzero(template[:, :, 3] == 255), 0)

    def test_each_group_is_recognized_without_other_buttons(self):
        for group, center in SKILL_GROUP_CENTERS_REFERENCE.items():
            with self.subTest(group=group):
                frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
                cv2.circle(frame, center, 18, (0, 220, 255), -1)
                self.assertEqual(group, selected_skill_group(frame))

    def test_ambiguous_group_buttons_are_rejected(self):
        frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
        for group in (1, 2):
            cv2.circle(frame, SKILL_GROUP_CENTERS_REFERENCE[group], 18, (0, 220, 255), -1)
        self.assertIsNone(selected_skill_group(frame))

    def test_partly_lit_rival_button_prevents_a_false_selection(self):
        frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
        cv2.circle(frame, SKILL_GROUP_CENTERS_REFERENCE[1], 18, (0, 220, 255), -1)
        cv2.circle(frame, SKILL_GROUP_CENTERS_REFERENCE[2], 10, (0, 220, 255), -1)
        self.assertIsNone(selected_skill_group(frame))

    def _field_with(self, *signals):
        vision = SimpleNamespace(
            match=lambda frame, spec: MatchResult(1.0, (0, 0), (1, 1)),
            passes=lambda match, spec: spec.name in signals,
        )
        return Navigator(SimpleNamespace(), vision).sandbox_cues_shown(object())

    def test_quick_switch_with_only_home_key_is_not_the_field(self):
        self.assertFalse(self._field_with(SANDBOX_TEMPLATES[1].name, "箱庭按键H"))

    def test_quick_switch_with_a_field_key_is_enough(self):
        for key in "CMQ":
            with self.subTest(key=key):
                self.assertTrue(self._field_with(SANDBOX_TEMPLATES[1].name, "箱庭按键" + key))

    def test_keycaps_without_map_need_two_hits(self):
        for key in "CHMQ":
            self.assertFalse(self._field_with("箱庭按键" + key))
        self.assertTrue(self._field_with("箱庭按键C", "箱庭按键H"))

    def test_badge_candidates_fall_back_on_missing_empty_or_failed_evidence(self):
        fallback = MatchResult(0.8, (20, 30), (10, 10))
        for evidence in (None, Mock(return_value=()), Mock(side_effect=ValueError)):
            with self.subTest(evidence=evidence):
                vision = SimpleNamespace(match_all=Mock(return_value=[fallback]))
                if evidence is not None:
                    vision.match_evidence_all = evidence
                nav = Navigator(SimpleNamespace(), vision)
                hits = nav._story_badge_template_candidates(None, object(), peak_radius=6)
                self.assertEqual((fallback,), hits)
                vision.match_all.assert_called_once()

    def test_badge_evidence_preserves_order_without_fallback(self):
        hits = (MatchResult(0.8, (2, 1), (2, 2)), MatchResult(0.9, (8, 9), (2, 2)))
        vision = SimpleNamespace(
            match_evidence_all=Mock(return_value=[SimpleNamespace(result=h) for h in hits]),
            match_all=Mock(),
        )
        nav = Navigator(SimpleNamespace(), vision)
        self.assertEqual(hits, nav._story_badge_template_candidates(None, object(), peak_radius=6))
        vision.match_all.assert_not_called()

    def test_badge_slot_fallback_only_accepts_candidates_in_the_anchor_slot(self):
        from src.tasks.map_trade.navigator_constants import StoryBadgeGrid

        frame = np.zeros((540, 960, 3), dtype=np.uint8)
        anchor = MatchResult(0.9, (95, 95), (10, 10), pixel_score=0.95, zncc_score=0.92)
        neighbor = MatchResult(0.99, (195, 95), (10, 10), pixel_score=1, zncc_score=1)
        hit = StoryBadgeDetection(best=StoryBadgeCandidate(5, anchor), runner_up=None)
        for evidence in (None, Mock(return_value=()), Mock(side_effect=ValueError)):
            with self.subTest(evidence=evidence):
                vision = SimpleNamespace(
                    match_slot_evidence=evidence, match_all=Mock(return_value=[neighbor, anchor])
                )
                nav = Navigator(SimpleNamespace(), vision)
                spec = dict(nav._badge_specs())[5]
                nav._badge_specs = lambda: ((5, spec),)
                nav._story_badge_grid = lambda *_: StoryBadgeGrid(100, 0, 100, 1)
                detections = nav._story_badge_grid_detections(frame, (hit,), (5,))
                self.assertEqual([d.best.result for d in detections], [anchor])
                vision.match_all.assert_called_once()

    def test_empty_slot_evidence_is_definitive_but_unsupported_matcher_falls_back(self):
        frame = np.zeros((540, 960, 3), dtype=np.uint8)
        cases = ((None, 1), (Mock(side_effect=TypeError), 1), (Mock(return_value=()), 0))
        for matcher, calls in cases:
            with self.subTest(matcher=matcher):
                vision = SimpleNamespace(
                    match=Mock(return_value=MatchResult(-1, (0, 0), (0, 0))),
                    passes=Mock(return_value=False),
                    match_slot_evidence=matcher,
                )
                result = ActionIconDetector(vision).detect(frame, ABSORB_ICON)
                self.assertEqual(ActionIconState.ABSENT, result.state)
                self.assertEqual(calls, vision.match.call_count)


class StoryBadgeTest(unittest.TestCase):
    def test_story_badge_detection_requires_dual_scores_and_candidate_margin(self):
        frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
        matches = {
            "story_cartridge_badge_06.png": (
                MatchResult(
                    STORY_BADGE_TEMPLATE_SCORE + 0.04,
                    (80, 930),
                    (30, 28),
                    pixel_score=STORY_BADGE_PIXEL_SCORE + 0.03,
                ),
            ),
            "story_cartridge_badge_08.png": (
                MatchResult(0.80, (81, 930), (31, 31), pixel_score=0.82),
            ),
        }
        vision = SimpleNamespace(
            match_all=lambda _frame, spec, **_kwargs: matches.get(
                Path(spec.file_name).name,
                (),
            ),
            ocr_text=lambda *_args, **_kwargs: "",
        )
        navigator = Navigator(SimpleNamespace(), vision)

        detection, reason = navigator._find_story_badge(frame, 6)

        self.assertEqual("", reason)
        self.assertIsNotNone(detection)
        self.assertEqual(6, detection.best.number)
        self.assertEqual(8, detection.runner_up.number)
        self.assertGreaterEqual(detection.margin, STORY_BADGE_MIN_MARGIN)

        matches["story_cartridge_badge_08.png"] = (
            MatchResult(0.96, (81, 930), (31, 31), pixel_score=0.97),
        )
        detection, reason = navigator._find_story_badge(frame, 6)
        self.assertIsNone(detection)
        self.assertIn("候选分差不足", reason)

    def test_story_badge_ranking_uses_alpha_zncc_discrimination(self):
        frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
        matches = {
            "story_cartridge_badge_06.png": (
                MatchResult(
                    0.96,
                    (80, 930),
                    (29, 29),
                    pixel_score=0.96,
                    zncc_score=0.91,
                ),
            ),
            "story_cartridge_badge_08.png": (
                MatchResult(
                    0.99,
                    (81, 930),
                    (29, 29),
                    pixel_score=0.99,
                    zncc_score=0.70,
                ),
            ),
        }
        vision = SimpleNamespace(
            match_all=lambda _frame, spec, **_kwargs: matches.get(
                Path(spec.file_name).name,
                (),
            ),
            ocr_text=lambda *_args, **_kwargs: "",
        )
        navigator = Navigator(SimpleNamespace(), vision)

        detection, reason = navigator._find_story_badge(frame, 6)

        self.assertEqual("", reason)
        self.assertIsNotNone(detection)
        self.assertEqual(6, detection.best.number)
        self.assertEqual(8, detection.runner_up.number)
        self.assertAlmostEqual(0.21, detection.margin)

    def test_story_badge_detection_records_matching_ocr_assistance(self):
        frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
        matches = {
            "story_cartridge_badge_06.png": (
                MatchResult(
                    STORY_BADGE_TEMPLATE_SCORE + 0.04,
                    (80, 930),
                    (29, 29),
                    pixel_score=STORY_BADGE_PIXEL_SCORE + 0.03,
                ),
            ),
            "story_cartridge_badge_08.png": (
                MatchResult(0.80, (81, 930), (29, 29), pixel_score=0.82),
            ),
        }
        ocr_calls = []

        def ocr_text(frame, name, **kwargs):
            ocr_calls.append((frame.shape, name, kwargs))
            return "6"

        vision = SimpleNamespace(
            match_all=lambda _frame, spec, **_kwargs: matches.get(
                Path(spec.file_name).name,
                (),
            ),
            ocr_text=ocr_text,
        )
        navigator = Navigator(SimpleNamespace(), vision)

        detection, reason = navigator._find_story_badge(frame, 6)

        self.assertEqual("", reason)
        self.assertIsNotNone(detection)
        self.assertEqual(6, detection.ocr_number)
        self.assertEqual("6", detection.ocr_text)
        self.assertEqual((272, 288, 3), ocr_calls[0][0])
        self.assertEqual("剧情角标数字辅助", ocr_calls[0][1])
        self.assertEqual(0, ocr_calls[0][2]["target_height"])
        self.assertEqual(
            STORY_BADGE_OCR_MIN_CONFIDENCE,
            ocr_calls[0][2]["minimum_threshold"],
        )

    def test_story_badge_ocr_cannot_relax_strict_template_thresholds(self):
        frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
        matches = {
            "story_cartridge_badge_06.png": (
                MatchResult(
                    STORY_BADGE_TEMPLATE_SCORE - 0.01,
                    (80, 930),
                    (29, 29),
                    pixel_score=STORY_BADGE_PIXEL_SCORE + 0.02,
                ),
            ),
            "story_cartridge_badge_08.png": (
                MatchResult(0.80, (81, 930), (29, 29), pixel_score=0.82),
            ),
        }
        vision = SimpleNamespace(
            match_all=lambda _frame, spec, **_kwargs: matches.get(
                Path(spec.file_name).name,
                (),
            ),
            ocr_text=lambda *_args, **_kwargs: self.fail(
                "OCR must not rescue a low-confidence template candidate"
            ),
        )
        navigator = Navigator(SimpleNamespace(), vision)

        detection, reason = navigator._find_story_badge(frame, 6)

        self.assertIsNone(detection)
        self.assertIn("未达到角标严格或编码恢复门槛", reason)

    def test_story_badge_encoded_recovery_requires_all_structural_gates(self):
        frame = np.zeros((1080, 1920, 3), dtype=np.uint8)

        for failed_gate, overrides in (
            ("match", {"score": STORY_BADGE_ENCODED_TEMPLATE_SCORE - 0.001}),
            ("pixel", {"pixel_score": STORY_BADGE_ENCODED_PIXEL_SCORE - 0.001}),
            ("zncc", {"zncc_score": STORY_BADGE_ENCODED_ZNCC_SCORE - 0.001}),
            (
                "margin",
                {
                    "runner_zncc": (
                        STORY_BADGE_ENCODED_ZNCC_SCORE
                        - STORY_BADGE_ENCODED_OCR_MARGIN
                        + 0.001
                    )
                },
            ),
        ):
            with self.subTest(failed_gate=failed_gate):
                score = overrides.get("score", STORY_BADGE_ENCODED_TEMPLATE_SCORE)
                pixel_score = overrides.get(
                    "pixel_score",
                    STORY_BADGE_ENCODED_PIXEL_SCORE,
                )
                zncc_score = overrides.get("zncc_score", STORY_BADGE_ENCODED_ZNCC_SCORE)
                runner_zncc = overrides.get(
                    "runner_zncc",
                    zncc_score - STORY_BADGE_ENCODED_MIN_MARGIN,
                )
                matches = {
                    "story_cartridge_badge_06.png": (
                        MatchResult(
                            score,
                            (80, 930),
                            (29, 29),
                            pixel_score=pixel_score,
                            zncc_score=zncc_score,
                        ),
                    ),
                    "story_cartridge_badge_08.png": (
                        MatchResult(
                            0.90,
                            (81, 930),
                            (29, 29),
                            pixel_score=0.90,
                            zncc_score=runner_zncc,
                        ),
                    ),
                }
                vision = SimpleNamespace(
                    match_all=lambda _frame, spec, **_kwargs: matches.get(
                        Path(spec.file_name).name,
                        (),
                    ),
                    # Below the encoded floors the badge still clears the
                    # grid floors, so only a digit read of 6 could accept it.
                    ocr_text=(
                        (lambda *_args, **_kwargs: self.fail(
                            "a lead below the OCR floor must not reach OCR"
                        ))
                        if failed_gate == "margin"
                        else (lambda *_args, **_kwargs: "")
                    ),
                )

                detection, reason = Navigator(
                    SimpleNamespace(),
                    vision,
                )._find_story_badge(frame, 6)

                self.assertIsNone(detection)
                self.assertIn(
                    "候选分差不足" if failed_gate == "margin" else "原尺寸候选OCR未确认",
                    reason,
                )

    def _encoded_badge_10_vs_19(self, ocr_reply, ocr_calls):
        """Badge 10 and its look-alike 19 as Leo's 1920x1080 clone read them.

        Scores are copied from the 2026-10-09 11:14:31 MapCollectionTask log:
        every frame put 10 one hair short of the strict pixel gate and only
        0.030 ZNCC ahead of 19 at the same slot.
        """

        matches = {
            "story_cartridge_badge_10.png": (
                MatchResult(
                    0.981,
                    (1685, 908),
                    (29, 29),
                    pixel_score=0.941,
                    zncc_score=0.896,
                    gradient_zncc_score=0.861,
                    edge_score=0.957,
                ),
            ),
            "story_cartridge_badge_19.png": (
                MatchResult(
                    0.976,
                    (1685, 908),
                    (29, 29),
                    pixel_score=0.956,
                    zncc_score=0.866,
                    gradient_zncc_score=0.862,
                    edge_score=0.950,
                ),
            ),
        }

        def ocr_text(*_args, **_kwargs):
            ocr_calls.append(1)
            return ocr_reply

        vision = SimpleNamespace(
            match_all=lambda _frame, spec, **_kwargs: matches.get(
                Path(spec.file_name).name,
                (),
            ),
            ocr_text=ocr_text,
        )
        return Navigator(SimpleNamespace(), vision)

    def test_story_badge_encoded_close_lead_is_settled_by_digit_ocr(self):
        frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
        calls: list[int] = []

        detection, reason = self._encoded_badge_10_vs_19("10", calls)._find_story_badge(
            frame,
            10,
        )

        self.assertEqual(reason, "")
        self.assertIsNotNone(detection)
        self.assertEqual(detection.best.number, 10)
        self.assertEqual(detection.runner_up.number, 19)
        self.assertEqual(detection.ocr_number, 10)
        self.assertAlmostEqual(detection.margin, 0.030, places=3)
        self.assertTrue(calls)

    def test_story_badge_encoded_close_lead_rejects_wrong_or_missing_digit(self):
        frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
        for reply, expected in (("19", "角标OCR数字冲突"), ("", "候选分差不足")):
            with self.subTest(reply=reply):
                detection, reason = Navigator._find_story_badge_from_detections(
                    self._encoded_badge_10_vs_19(reply, []),
                    frame,
                    10,
                    self._encoded_badge_10_vs_19(reply, [])._story_badge_detections(frame),
                )

                self.assertIsNone(detection)
                self.assertIn(expected, reason)

    def _native_badge_16_behind_18(self, ocr_reply, ocr_calls, runner_zncc=0.868):
        """Badge 16 losing its own slot to 18, as Leo's clone read it.

        Scores are copied from the 2026-10-09 13:30:36 MapCollectionTask log:
        the 18 template beat 16 by 0.010 ZNCC on every frame for two minutes.
        """

        matches = {
            "story_cartridge_badge_18.png": (
                MatchResult(
                    0.978,
                    (1024, 908),
                    (29, 29),
                    pixel_score=0.942,
                    zncc_score=0.878,
                    gradient_zncc_score=0.853,
                    edge_score=0.970,
                ),
            ),
            "story_cartridge_badge_16.png": (
                MatchResult(
                    0.977,
                    (1024, 908),
                    (29, 29),
                    pixel_score=0.934,
                    zncc_score=runner_zncc,
                    gradient_zncc_score=0.808,
                    edge_score=0.963,
                ),
            ),
        }

        def ocr_text(*_args, **_kwargs):
            ocr_calls.append(1)
            return ocr_reply

        vision = SimpleNamespace(
            match_all=lambda _frame, spec, **_kwargs: matches.get(
                Path(spec.file_name).name,
                (),
            ),
            ocr_text=ocr_text,
        )
        return Navigator(SimpleNamespace(), vision)

    def test_story_badge_close_native_runner_up_is_settled_by_digit_ocr(self):
        frame = np.zeros((1080, 1920, 3), dtype=np.uint8)

        detection, reason = self._native_badge_16_behind_18("16", [])._find_story_badge(
            frame,
            16,
        )

        self.assertEqual("", reason)
        self.assertIsNotNone(detection)
        self.assertEqual(16, detection.best.number)
        self.assertEqual(18, detection.runner_up.number)
        self.assertEqual("native_runner", detection.recovery_mode)
        self.assertEqual(16, detection.ocr_number)

    def test_story_badge_native_runner_up_needs_the_target_digit(self):
        frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
        for reply in ("18", ""):
            with self.subTest(reply=reply):
                detection, _reason = self._native_badge_16_behind_18(
                    reply,
                    [],
                )._find_story_badge(frame, 16)

                self.assertIsNone(detection)

    def test_story_badge_far_native_runner_up_is_not_promoted(self):
        frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
        calls: list[int] = []

        detection, _reason = self._native_badge_16_behind_18(
            "16",
            calls,
            runner_zncc=0.878 - STORY_BADGE_NATIVE_RUNNER_MAX_GAP - 0.001,
        )._find_story_badge(frame, 16)

        self.assertIsNone(detection)
        self.assertEqual([], calls)

    def test_story_badge_look_alike_winner_is_not_taken_as_itself(self):
        # Searching 18 on the same slot: 18 leads 16 by only 0.010, far below
        # the lead any tier needs, so it must not be accepted as 18.
        frame = np.zeros((1080, 1920, 3), dtype=np.uint8)

        detection, _reason = self._native_badge_16_behind_18("16", [])._find_story_badge(
            frame,
            18,
        )

        self.assertIsNone(detection)

    def test_story_badge_encoded_lead_below_ocr_floor_skips_ocr(self):
        frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
        matches = {
            "story_cartridge_badge_10.png": (
                MatchResult(
                    0.981,
                    (1685, 908),
                    (29, 29),
                    pixel_score=0.941,
                    zncc_score=0.896,
                ),
            ),
            "story_cartridge_badge_19.png": (
                MatchResult(
                    0.976,
                    (1685, 908),
                    (29, 29),
                    pixel_score=0.936,
                    zncc_score=0.896 - STORY_BADGE_ENCODED_OCR_MARGIN + 0.001,
                ),
            ),
        }
        vision = SimpleNamespace(
            match_all=lambda _frame, spec, **_kwargs: matches.get(
                Path(spec.file_name).name,
                (),
            ),
            ocr_text=lambda *_args, **_kwargs: self.fail(
                "a lead below the OCR floor must not reach OCR"
            ),
        )
        navigator = Navigator(SimpleNamespace(), vision)

        detection, reason = navigator._find_story_badge_from_detections(
            frame,
            10,
            navigator._story_badge_detections(frame),
        )

        self.assertIsNone(detection)
        self.assertIn("候选分差不足", reason)

    def test_story_badge_detection_rejects_conflicting_ocr_number(self):
        frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
        matches = {
            "story_cartridge_badge_06.png": (
                MatchResult(0.99, (80, 930), (30, 28), pixel_score=0.98),
            ),
            "story_cartridge_badge_08.png": (
                MatchResult(0.80, (81, 930), (31, 31), pixel_score=0.82),
            ),
        }
        vision = SimpleNamespace(
            match_all=lambda _frame, spec, **_kwargs: matches.get(
                Path(spec.file_name).name,
                (),
            ),
            ocr_text=lambda *_args, **_kwargs: "8",
        )
        navigator = Navigator(SimpleNamespace(), vision)

        detection, reason = navigator._find_story_badge(frame, 6)

        self.assertIsNone(detection)
        self.assertIn("角标OCR数字冲突", reason)
        self.assertIn("模板=6", reason)
        self.assertIn("OCR=8", reason)

    def test_story_badge_detection_rejects_duplicate_target_number(self):
        frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
        matches = {
            "story_cartridge_badge_06.png": (
                MatchResult(0.99, (80, 930), (30, 28), pixel_score=0.98),
                MatchResult(0.98, (480, 930), (30, 28), pixel_score=0.97),
            ),
            "story_cartridge_badge_08.png": (
                MatchResult(0.80, (81, 930), (31, 31), pixel_score=0.82),
                MatchResult(0.79, (481, 930), (31, 31), pixel_score=0.81),
            ),
        }
        vision = SimpleNamespace(
            match_all=lambda _frame, spec, **_kwargs: matches.get(
                Path(spec.file_name).name,
                (),
            ),
            ocr_text=lambda *_args, **_kwargs: "",
        )
        navigator = Navigator(SimpleNamespace(), vision)

        detection, reason = navigator._find_story_badge(frame, 6)

        self.assertIsNone(detection)
        self.assertIn("同一编号出现2个有效位置", reason)

    def test_story_badge_duplicate_resolved_by_single_ocr_confirmation(self):
        frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
        matches = {
            "story_cartridge_badge_06.png": (
                MatchResult(0.99, (80, 930), (30, 28), pixel_score=0.98, zncc_score=0.90),
                MatchResult(0.98, (480, 930), (30, 28), pixel_score=0.97, zncc_score=0.80),
            ),
            "story_cartridge_badge_08.png": (
                MatchResult(0.80, (81, 930), (31, 31), pixel_score=0.82, zncc_score=0.70),
                MatchResult(0.79, (481, 930), (31, 31), pixel_score=0.81, zncc_score=0.60),
            ),
        }

        # Only the first duplicate position carries a readable digit.
        frame[942:947, 93:98] = 255

        def fake_ocr_text(prepared, *_args, **_kwargs):
            if float(np.max(prepared)) > 200:
                return "6"
            return ""

        vision = SimpleNamespace(
            match_all=lambda _frame, spec, **_kwargs: matches.get(
                Path(spec.file_name).name,
                (),
            ),
            ocr_text=fake_ocr_text,
        )
        navigator = Navigator(SimpleNamespace(), vision)

        detection, reason = navigator._find_story_badge(frame, 6)

        self.assertEqual(reason, "")
        self.assertIsNotNone(detection)
        self.assertEqual(detection.best.number, 6)
        self.assertEqual(detection.best.result.position[0], 80)
        self.assertEqual(detection.ocr_number, 6)


class StoryBadgeOcrFallbackTest(unittest.TestCase):
    @staticmethod
    def _navigator(ocr_results):
        vision = SimpleNamespace(
            ocr_text=lambda *_args, **_kwargs: ocr_results.pop(0)
            if ocr_results
            else "",
        )
        return Navigator(SimpleNamespace(), vision)

    def test_ocr_number_retries_with_raw_grayscale_when_binary_read_is_empty(self):
        frame = np.zeros((200, 200, 3), dtype=np.uint8)
        frame[80:100, 90:110] = 255
        navigator = self._navigator(["", "8"])

        number, text = navigator._story_badge_ocr_number(
            frame,
            MatchResult(1.0, (80, 80), (30, 30)),
        )

        self.assertEqual(8, number)
        self.assertEqual("8", text)

    def test_ocr_number_returns_none_without_any_readable_digit(self):
        frame = np.zeros((200, 200, 3), dtype=np.uint8)
        navigator = self._navigator(["", ""])

        number, text = navigator._story_badge_ocr_number(
            frame,
            MatchResult(1.0, (80, 80), (30, 30)),
        )

        self.assertIsNone(number)
        self.assertEqual("", text)

    def test_ocr_frame_trims_even_crops_to_keep_mask_centered(self):
        prepared = Navigator._story_badge_ocr_frame(
            np.zeros((60, 60, 3), dtype=np.uint8),
            MatchResult(1.0, (10, 10), (14, 14)),
        )

        self.assertEqual(
            2 * 32 + 208,
            prepared.shape[0],
        )
        # The digit area derives from an odd (13px) crop, so the horizontal
        # upscale keeps an odd source ratio instead of a half-pixel center.
        self.assertEqual(2 * 40 + 208, prepared.shape[1])


class StoryBadgeRunnerTierTest(unittest.TestCase):
    @staticmethod
    def _grid_detection() -> StoryBadgeDetection:
        best = StoryBadgeCandidate(
            8,
            MatchResult(
                0.9755,
                (407, 462),
                (14, 14),
                pixel_score=0.9206,
                zncc_score=0.8060,
            ),
        )
        runner = StoryBadgeCandidate(
            5,
            MatchResult(
                0.9767,
                (400, 462),
                (14, 14),
                pixel_score=0.9204,
                zncc_score=0.8136,
            ),
        )
        return StoryBadgeDetection(best=best, runner_up=runner)

    def test_runner_up_with_full_floors_is_promoted(self):
        promoted = Navigator._story_badge_grid_runner_detections(
            5,
            (self._grid_detection(),),
        )

        self.assertEqual(1, len(promoted))
        self.assertEqual("slot_grid_runner", promoted[0].recovery_mode)
        self.assertEqual(5, promoted[0].best.number)

    def test_runner_below_structural_floors_is_not_promoted(self):
        detection = self._grid_detection()
        weak_runner = StoryBadgeCandidate(
            5,
            MatchResult(
                0.90,
                (400, 462),
                (14, 14),
                pixel_score=0.80,
                zncc_score=0.60,
            ),
        )
        weak = StoryBadgeDetection(best=detection.best, runner_up=weak_runner)

        self.assertEqual(
            (),
            Navigator._story_badge_grid_runner_detections(5, (weak,)),
        )

    def test_promoted_runner_requires_digit_ocr_confirmation(self):
        frame = np.zeros((540, 960, 3), dtype=np.uint8)
        frame[468:474, 403:409] = 255
        promoted = Navigator._story_badge_grid_runner_detections(
            5,
            (self._grid_detection(),),
        )

        def ocr_text(prepared, *_args, **_kwargs):
            return "5" if float(np.max(prepared)) > 200 else ""

        confirming = Navigator(
            SimpleNamespace(),
            SimpleNamespace(ocr_text=ocr_text),
        )
        detection, reason = confirming._find_story_badge_from_detections(
            frame,
            5,
            promoted,
        )
        self.assertEqual("", reason)
        self.assertIsNotNone(detection)
        self.assertEqual("slot_grid_runner", detection.recovery_mode)
        self.assertEqual(5, detection.ocr_number)

        empty = Navigator(
            SimpleNamespace(),
            SimpleNamespace(ocr_text=lambda *_args, **_kwargs: ""),
        )
        detection, reason = empty._find_story_badge_from_detections(
            frame,
            5,
            promoted,
        )
        self.assertIsNone(detection)
        self.assertIn("角标次优候选OCR未确认", reason)
