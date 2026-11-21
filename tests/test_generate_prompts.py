#!/usr/bin/env python3
"""Tests for generate_prompts.py — stdlib unittest, no network."""

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import generate_prompts as gp


CARDS = {
    "character_cards": {
        "_usage_note": "ignore me",
        "ADA": {
            "full_name": "ADAEZE (ADA) OKAFOR",
            "image_prompt_card": "VERBATIM ADA CARD.",
            "mandatory_always": "MANDATORY ADA SCAR.",
        },
        "ZION": {
            "full_name": "ZION ADEYEMI",
            "image_prompt_card": "VERBATIM ZION CARD.",
            "mandatory_always": "MANDATORY ZION JAW.",
        },
    }
}
CONFIG = {"series": {"overall_aesthetic": (
    "Dark luxury meets African mysticism. Not Nollywood low-budget. "
    "Not Western fantasy. Entirely its own identity."
)}}


class FakeScene:
    def __init__(self, number, text, mood="romance_tension"):
        self.number = number
        self.text = text
        self.mood = mood


def make_episode(tmp, script_text, cards=None, config=None, refs=None):
    """Creates a minimal episode folder and returns (root, base, script_path)."""
    root = Path(tmp)
    base = root / "ashes-of-the-chosen"
    ep = base / "episode-01"
    ep.mkdir(parents=True)
    script = ep / "episode_01_script.txt"
    script.write_text(script_text, encoding="utf-8")
    (root / "character_cards.json").write_text(
        json.dumps(cards or CARDS), encoding="utf-8")
    (root / "series_config.json").write_text(
        json.dumps(config or CONFIG), encoding="utf-8")
    if refs:
        for name, files in refs.items():
            folder = root / "assets" / "characters" / name
            folder.mkdir(parents=True, exist_ok=True)
            for f in files:
                (folder / f).write_bytes(b"x")
    return root, base, script


SCRIPT = """TITLE: test
[SCENE 1 - MOOD: romance_tension]
(Visual: Close-up of Ada in a market.)
Ada walked on.

[SCENE 2 - MOOD: covenant_villain]
(Visual: A wide shot of an empty hall.)
Zion waited.

"""


class TestHelpers(unittest.TestCase):
    def test_shot_type_first_from_visual(self):
        self.assertEqual(gp.shot_from_visual("Close-up of Ada."), "Close-up")
        self.assertEqual(gp.shot_from_visual("A WIDE establishing shot."), "WIDE")
        self.assertEqual(gp.shot_from_visual("over-the-shoulder angle"),
                         "over-the-shoulder")
        self.assertIsNone(gp.shot_from_visual("A crowded street."))

    def test_medium_close_up_beats_plain_close_up(self):
        self.assertEqual(gp.shot_from_visual("a medium close-up of Ada"),
                         "medium close-up")

    def test_not_sentences_dropped(self):
        clean, dropped = gp.strip_not_prefixes(CONFIG["series"]["overall_aesthetic"])
        self.assertEqual(len(dropped), 2)
        self.assertIn("Not Nollywood low-budget.", dropped)
        self.assertIn("Not Western fantasy.", dropped)
        self.assertNotIn("Not ", clean)
        self.assertIn("Dark luxury meets African mysticism.", clean)

    def test_visual_note_extracted_from_script(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, base, script = make_episode(tmp, SCRIPT)
            notes = gp.load_visual_notes(script)
        self.assertIn("Close-up of Ada in a market.", notes[1])
        self.assertIn("wide shot", notes[2].lower())

    def test_character_detection(self):
        names = gp.character_names("Ada met Zion.", "", CARDS)
        self.assertEqual(names, ["ADA", "ZION"])
        self.assertEqual(gp.character_names("Nobody here.", "", CARDS), [])

    def test_image_plan_contract(self):
        # Default 2 images per scene for every scene (M4 accepts scene_NNa/b).
        self.assertEqual(gp.image_plan(1),
                         [("1a", "scene_01a.png"), ("1b", "scene_01b.png")])
        self.assertEqual(gp.image_plan(3),
                         [("3a", "scene_03a.png"), ("3b", "scene_03b.png")])
        self.assertEqual(gp.image_plan(3, images_per_scene=1),
                         [("3", "scene_03.png")])

    def test_references_blocked_per_character_and_cap(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("ada", "zion"):
                folder = root / "assets" / "characters" / name
                folder.mkdir(parents=True)
                for i in range(3):
                    (folder / f"ref_{i}.jpg").write_bytes(b"x")
            refs, per_char = gp.find_references(["ADA", "ZION"], repo_root=root)
        self.assertEqual(len(refs), 4)
        # Contiguous blocks: 2 Ada, then 2 Zion (not interleaved).
        self.assertEqual([p.parent.name for p in refs],
                         ["ada", "ada", "zion", "zion"])
        self.assertEqual(len(per_char["ADA"]), 2)
        self.assertEqual(len(per_char["ZION"]), 2)

    def test_reference_sentence_indices(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name, count in (("ada", 2), ("zion", 2)):
                folder = root / "assets" / "characters" / name
                folder.mkdir(parents=True)
                for i in range(count):
                    (folder / f"ref_{i}.jpg").write_bytes(b"x")
            refs, per_char = gp.find_references(["ADA", "ZION"], repo_root=root)
        sentence = gp.reference_sentence(per_char)
        self.assertEqual(sentence,
                         "Ada looks like images 0 to 1; Zion looks like images 2 to 3.")

    def test_ada_plus_zion_zion_has_none_ada_gets_four(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "assets" / "characters" / "ada"
            folder.mkdir(parents=True)
            for i in range(4):
                (folder / f"ref_{i}.jpg").write_bytes(b"x")
            # zion folder exists but has no ref_* files
            (root / "assets" / "characters" / "zion").mkdir(parents=True)
            refs, per_char = gp.find_references(["ADA", "ZION"], repo_root=root)
        self.assertEqual(len(refs), 4)
        self.assertEqual([p.parent.name for p in refs], ["ada"] * 4)
        self.assertEqual(len(per_char["ADA"]), 4)
        self.assertEqual(per_char["ZION"], [])
        sentence = gp.reference_sentence(per_char)
        self.assertEqual(sentence, "Ada looks like images 0 to 3.")
        self.assertNotIn("Zion", sentence)

    def test_both_have_files_split_two_and_two(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("ada", "zion"):
                folder = root / "assets" / "characters" / name
                folder.mkdir(parents=True)
                for i in range(3):
                    (folder / f"ref_{i}.jpg").write_bytes(b"x")
            refs, per_char = gp.find_references(["ADA", "ZION"], repo_root=root)
        self.assertEqual(len(refs), 4)
        self.assertEqual(len(per_char["ADA"]), 2)
        self.assertEqual(len(per_char["ZION"]), 2)
        self.assertEqual(gp.reference_sentence(per_char),
                         "Ada looks like images 0 to 1; Zion looks like images 2 to 3.")

    def test_neither_has_files_no_refs_no_sentence(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("ada", "zion"):
                (root / "assets" / "characters" / name).mkdir(parents=True)
            refs, per_char = gp.find_references(["ADA", "ZION"], repo_root=root)
        self.assertEqual(refs, [])
        self.assertEqual(per_char, {"ADA": [], "ZION": []})
        self.assertIsNone(gp.reference_sentence(per_char))

    def test_missing_reference_folder_warns(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertLogs("generate_prompts", level="WARNING") as logs:
                refs, per_char = gp.find_references(["ADA"], repo_root=tmp)
        self.assertEqual(refs, [])
        self.assertEqual(per_char, {"ADA": []})
        self.assertIn("No reference folder", "\n".join(logs.output))

    def test_fallback_shot_rules(self):
        self.assertEqual(gp.fallback_shot([], 0), "Wide shot")
        self.assertEqual(gp.fallback_shot(["ADA", "ZION"], 0), "Medium shot")
        self.assertEqual(gp.fallback_shot(["ADA"], 0), "Close-up")
        self.assertEqual(gp.fallback_shot(["ADA"], 1), "Medium shot")

    def test_prompt_order(self):
        prompt = gp.build_prompt(
            "Close-up", ["VERBATIM ADA CARD.", "MANDATORY ADA SCAR."],
            "A market scene.", "Cinematic lighting.", "Dark luxury.", ["ref.jpg"]
        )
        self.assertTrue(prompt.startswith("Close-up"))
        self.assertLess(prompt.index("Close-up"), prompt.index("VERBATIM ADA CARD."))
        self.assertLess(prompt.index("MANDATORY ADA SCAR."), prompt.index("A market"))
        self.assertLess(prompt.index("A market"), prompt.index("Cinematic lighting."))
        self.assertLess(prompt.index("Cinematic lighting."), prompt.index("Dark luxury."))
        self.assertTrue(prompt.endswith(gp.REFERENCE_PHRASE))


class TestGenerate(unittest.TestCase):
    def test_full_generation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, base, script = make_episode(
                tmp, SCRIPT,
                refs={"ada": ["ref_1.jpg", "ref_2.jpg"]}
            )
            entries, dropped = gp.generate_prompts(1, output_dir=base, repo_root=root)
        # Default 2 images per scene: 2 scenes x 2 = 4 entries.
        self.assertEqual(len(entries), 4)
        self.assertEqual([e["file_name"] for e in entries],
                         ["scene_01a.png", "scene_01b.png",
                          "scene_02a.png", "scene_02b.png"])
        self.assertEqual(len(dropped), 2)
        first = entries[0]
        self.assertEqual(first["image_label"], "1a")
        self.assertEqual(first["characters"], ["ADA"])
        self.assertEqual(len(first["reference_paths"]), 2)
        self.assertTrue(first["prompt"].startswith("Close-up"))
        self.assertIn("VERBATIM ADA CARD.", first["prompt"])
        self.assertIn("MANDATORY ADA SCAR.", first["prompt"])
        self.assertNotIn("Not Nollywood", first["prompt"])

    def test_no_character_means_no_references(self):
        script = ("TITLE: test\n[SCENE 1 - MOOD: wilderness]\n"
                  "(Visual: An empty road.)\nNothing moved.\n")
        with tempfile.TemporaryDirectory() as tmp:
            root, base, script_path = make_episode(
                tmp, script, refs={"ada": ["ref_1.jpg"]})
            entries, _ = gp.generate_prompts(1, output_dir=base, repo_root=root)
        self.assertEqual(entries[0]["characters"], [])
        self.assertEqual(entries[0]["reference_paths"], [])
        self.assertNotIn(gp.REFERENCE_PHRASE, entries[0]["prompt"])

    def test_fallback_shots_alternate(self):
        script = ("TITLE: test\n[SCENE 1 - MOOD: romance_tension]\n"
                  "(Visual: Ada in a room.)\nAda waited.\n")
        with tempfile.TemporaryDirectory() as tmp:
            root, base, script_path = make_episode(tmp, script)
            entries, _ = gp.generate_prompts(1, output_dir=base, repo_root=root)
        self.assertTrue(entries[0]["prompt"].startswith("Close-up"))
        self.assertTrue(entries[1]["prompt"].startswith("Medium shot"))

    def test_no_character_uses_wide_shot(self):
        script = ("TITLE: test\n[SCENE 1 - MOOD: wilderness]\n"
                  "(Visual: An empty road.)\nNothing moved.\n")
        with tempfile.TemporaryDirectory() as tmp:
            root, base, script_path = make_episode(tmp, script)
            entries, _ = gp.generate_prompts(1, output_dir=base, repo_root=root)
        self.assertTrue(entries[0]["prompt"].startswith("Wide shot"))

    def test_overrides(self):
        script = ("TITLE: test\n[SCENE 1 - MOOD: romance_tension]\n"
                  "(Visual: Ada in a room.)\nAda waited.\n")
        with tempfile.TemporaryDirectory() as tmp:
            root, base, script_path = make_episode(
                tmp, script, refs={"ada": ["ref_1.jpg"]})
            ov = {
                "character_text": {"ADA": "CUSTOM ADA TEXT."},
                "scenes": {"1": {"mood": "", "shot": "Wide shot"}},
                "reference_folder": {"ADA": "phase1"},
            }
            (base / "episode-01" / "episode_01_prompt_overrides.json").write_text(
                json.dumps(ov), encoding="utf-8")
            entries, _ = gp.generate_prompts(1, output_dir=base, repo_root=root)
        first = entries[0]
        self.assertTrue(first["prompt"].startswith("Wide shot"))
        self.assertIn("CUSTOM ADA TEXT.", first["prompt"])
        self.assertIn("MANDATORY ADA SCAR.", first["prompt"])
        # mood "" removes mood words entirely.
        self.assertNotIn("Cinematic lighting", first["prompt"])

    def test_reference_folder_fallback_warns(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "assets" / "characters" / "ada"
            folder.mkdir(parents=True)
            (folder / "ref_1.jpg").write_bytes(b"x")
            with self.assertLogs("generate_prompts", level="WARNING") as logs:
                refs, _ = gp.find_references(
                    ["ADA"], repo_root=root,
                    reference_folder={"ADA": "missing_subfolder"})
        self.assertEqual(len(refs), 1)
        self.assertIn("falling back", "\n".join(logs.output))

    def test_print_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, base, script = make_episode(tmp, SCRIPT)
            with mock.patch.object(gp, "generate_prompts",
                                   return_value=([], [])):
                buf = io.StringIO()
                with redirect_stdout(buf):
                    code = gp.main(["--episode", "1", "--print"])
        self.assertEqual(code, 0)


class TestLint(unittest.TestCase):
    def _entry(self, prompt, refs=1, characters=None):
        return {"scene": 1, "image_label": "1a", "prompt": prompt,
                "reference_paths": ["r" ] * refs, "characters": characters or []}

    def test_clean_prompt_passes(self):
        prompt = ("Close-up. Young Nigerian woman, deep brown skin. "
                  "A market scene. MANDATORY IN EVERY IMAGE: small scar above left eyebrow. "
                  "Ada looks like images 0 to 0.")
        results, ok = gp.lint_prompts([self._entry(prompt, refs=1)])
        self.assertTrue(ok, [r for r in results if not r[2]])

    def test_each_rule_can_fail(self):
        scar = "MANDATORY IN EVERY IMAGE: small scar above left eyebrow."
        cases = [
            ("A market scene without a shot.", "starts_with_shot"),
            ("Close-up. Not a good look.", "no_not_sentence"),
            ("Close-up. A [bracket] here.", "no_brackets"),
            ("Close-up. Same line. Same line.", "no_duplicate_sentence"),
            ("Close-up. " + ("x " * 1000), "length_le_1800"),
            ("Close-up. Ada looks like images 0 to 0.", "zero_refs_no_mapping"),
            ("Close-up. Ada looks like images 0 to 3.", "mapping_indices_valid"),
            ("Close-up. Young Nigerian woman, deep brown skin.", "ada_has_scar"),
        ]
        for prompt, expected_rule in cases:
            with self.subTest(rule=expected_rule):
                refs = 0 if expected_rule == "zero_refs_no_mapping" else 1
                results, ok = gp.lint_prompts([self._entry(prompt, refs=refs)])
                failed = {r for r in results if not r[2]}
                self.assertFalse(ok, f"expected {expected_rule} to fail: {prompt[:30]}")
                self.assertTrue(any(rule == expected_rule for _, rule, _, _ in failed),
                                f"{expected_rule} not in {failed}")

    def test_lint_flag_exit_codes(self):
        good = self._entry("Close-up. A clean scene.")
        with mock.patch.object(gp, "generate_prompts", return_value=([good], [])):
            with redirect_stdout(io.StringIO()):
                self.assertEqual(gp.main(["--episode", "1", "--lint"]), 0)
        bad = self._entry("A scene with no shot type.")
        with mock.patch.object(gp, "generate_prompts", return_value=([bad], [])):
            buf = io.StringIO()
            with redirect_stdout(buf):
                self.assertEqual(gp.main(["--episode", "1", "--lint"]), 1)
        self.assertIn("FAIL", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
