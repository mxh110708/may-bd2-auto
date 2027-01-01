"""The 亲密度谈心 answer bank (src/tasks/affinity/data/counseling.json, Leo
2026-10-21); also run by the daily character-list job after a refresh."""

from __future__ import annotations

import unittest

from src.tasks.affinity import answers


class BankTest(unittest.TestCase):
    def test_patrol_armor_uses_the_same_costume_as_the_character_book(self):
        from src.tasks.fiend_hunt import costumes

        armor = answers.find_costume("巡逻战甲", "拉菲娜")
        self.assertEqual("Rafina_4", armor.id)
        self.assertEqual(15, len(armor.questions))
        pick = answers.pick_answer(["藏在表里的电池。", "发条里储存的能量。"], armor)
        self.assertEqual((1, True), (pick.index, pick.known))
        costume = costumes.book().costume(armor.id)
        self.assertEqual(
            ("拉菲娜", "巡逻战甲", "系统封锁"), (costume.character, costume.name, costume.skill)
        )
        self.assertEqual(((4, 3), (1, 1, 1)), (costume.sp, costume.burst_sp))
        self.assertIsNotNone(costumes.portrait(armor.id))

    def test_bank_has_every_costume_with_fifteen_questions(self):
        costumes = answers.bank()
        self.assertGreaterEqual(len(costumes), 22)
        for costume in costumes:
            self.assertEqual(len(costume.questions), 15, costume.id)
            self.assertTrue(costume.costume and costume.character, costume.id)

    def test_costume_found_by_its_game_names(self):
        self.assertEqual(answers.find_costume("白色猫咪", "鲁").id, "Rou_1")
        self.assertEqual(answers.find_costume("剑后", "席比雅").id, "Sylvia_2")
        # 繁中 client and a misread character
        self.assertEqual(answers.find_costume("沙漠之花", "席比雅").id, "Sylvia_1")
        self.assertEqual(answers.find_costume("澄心无邪兔女郎", "提尔").id, "Tyr_2")
        self.assertIsNone(answers.find_costume("没有这件衣服", "某人"))

    def test_best_answer_picked_in_either_order(self):
        rou = answers.find_costume("白色猫咪", "鲁")
        pick = answers.pick_answer(["想去草地那边。", "想去山洞那边。"], rou)
        self.assertEqual((pick.index, pick.known), (0, True))
        pick = answers.pick_answer(["想去山洞那边", "想去草地那边"], rou)
        self.assertEqual((pick.index, pick.known), (1, True))

    def test_misread_answers_still_match(self):
        rou = answers.find_costume("白色猫咪", "鲁")
        misread = ["夸奖鲁的身体很柔", "试着模仿鲁的动作。"]
        self.assertEqual(answers.pick_answer(misread, rou).index, 1)

    def test_same_answers_in_two_questions_follow_the_question_on_screen(self):
        # 暗黑圣女: 有/没有 in two questions with opposite values.
        saint = next(c for c in answers.bank() if c.costume == answers.normalize("暗黑圣女"))
        prank = "店长曾经捉弄过朋友吗？"
        prayer = "店长，你有没有过那种虔诚祈祷之后，愿望真的实现了的经历？"
        self.assertEqual(0, answers.pick_answer(["有。", "没有。"], saint, prank).index)
        self.assertEqual(1, answers.pick_answer(["有。", "没有。"], saint, prayer).index)

    def test_every_simplified_answer_picks_the_best_one(self):
        """Each bank question in Simplified Chinese, both orders."""
        import json

        data = json.loads(answers.BANK_FILE.read_text(encoding="utf-8"))
        wrong = []
        for entry in data["costumes"]:
            costume = answers.find_costume(
                entry.get("costume_zh_cn"),
                entry.get("character_zh_cn"),
            )
            self.assertIsNotNone(costume, entry.get("costume_zh_cn"))
            self.assertEqual(str(entry["id"]), costume.id)
            for question in entry["questions"]:
                values = [answer["exp"] for answer in question["answers"]]
                reads = [a["text"].get("cn") for a in question["answers"]]
                screen = question["prompt"].get("cn")
                for order in ((0, 1), (1, 0)):
                    pick = answers.pick_answer([reads[i] for i in order], costume, screen)
                    if values[order[pick.index]] != max(values):
                        wrong.append((entry["id"], question["id"], order))
        self.assertEqual([], wrong)

    def test_unknown_question_takes_the_first(self):
        rou = answers.find_costume("白色猫咪", "鲁")
        pick = answers.pick_answer(["完全不同的话", "另外一句话"], rou)
        self.assertEqual((pick.index, pick.known), (0, False))

    def test_costume_not_in_the_bank_takes_the_first(self):
        # Leo 2026-11-22: 题库没抓到的话 应该要固定选第一个. 鲁's answers, but
        # the costume on screen is not in the bank: no guessing from them.
        for choices in (["想去山洞那边。", "想去草地那边。"], ["想去山洞那边。", "想去草地那边。"]):
            pick = answers.pick_answer(choices, None)
            self.assertEqual((pick.index, pick.known), (0, False))
            self.assertIn("第一个", pick.why)

    def test_new_costume_found_by_simplified_name(self):
        import json
        import tempfile
        from pathlib import Path

        entry = {
            "id": "Venaka_3",
            "character_zh_cn": "贝那卡",
            "costume_zh_cn": "折桂之姿",
            "questions": [
                {
                    "id": 1,
                    "prompt": {"cn": "店长喜欢赢吗？"},
                    "answers": [
                        {"exp": 80, "text": {"cn": "还好。"}},
                        {"exp": 100, "text": {"cn": "当然！"}},
                    ],
                }
            ],
        }
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "counseling.json"
            path.write_text(json.dumps({"costumes": [entry]}, ensure_ascii=False), encoding="utf-8")
            simplified = answers.find_costume("折桂之姿", "贝那卡", path)
            self.assertEqual("Venaka_3", simplified.id)
            pick = answers.pick_answer(["还好。", "当然！"], simplified)
            self.assertEqual((pick.index, pick.known), (1, True))


if __name__ == "__main__":
    unittest.main()
