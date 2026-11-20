#!/usr/bin/env python3
"""Tests for review_images.py â€” stdlib unittest, no network."""

import io
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import review_images as ri


def make_image(path, size, colour="black"):
    cmd = ["ffmpeg", "-y", "-f", "lavfi", "-i",
           f"color=c={colour}:s={size}:d=1", "-frames:v", "1", str(path)]
    subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True)


def make_episode(tmp, count=3):
    root = Path(tmp)
    base = root / "ashes-of-the-chosen"
    ep = base / "episode-01"
    ep.mkdir(parents=True)
    specs = [{"image_label": f"{i}", "file_name": f"scene_{i:02d}.png"}
             for i in range(1, count + 1)]
    (ep / "episode_01_image_prompts.json").write_text(
        json.dumps(specs), encoding="utf-8")
    (ep / "episode_01_image_manifest.json").write_text(
        json.dumps([{"label": s["image_label"], "file": s["file_name"]}
                    for s in specs]), encoding="utf-8")
    return root, base, ep


class TestChecks(unittest.TestCase):
    def test_good_image(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "good.png"
            make_image(p, "180x320", "0x204060")
            checks, flags = ri.check_image(p, {})
        self.assertTrue(checks["exists"])
        self.assertTrue(checks["decodes"])
        self.assertEqual(checks["pixels"], [180, 320])
        self.assertTrue(checks["aspect_ok"])
        self.assertNotIn("blank_or_flat", flags)

    def test_wrong_aspect(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "square.png"
            make_image(p, "200x200", "0x204060")
            checks, flags = ri.check_image(p, {})
        self.assertFalse(checks["aspect_ok"])
        self.assertIn("wrong_aspect", flags)

    def test_black_image_flagged(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "black.png"
            make_image(p, "180x320", "black")
            checks, flags = ri.check_image(p, {})
        self.assertIn("blank_or_flat", flags)

    def test_duplicate_detected(self):
        with tempfile.TemporaryDirectory() as tmp:
            a = Path(tmp) / "a.png"
            b = Path(tmp) / "b.png"
            make_image(a, "180x320", "0x204060")
            b.write_bytes(a.read_bytes())
            digest_map = {}
            _, flags_a = ri.check_image(a, digest_map)
            _, flags_b = ri.check_image(b, digest_map)
        self.assertEqual(flags_a, [])
        self.assertTrue(any(f.startswith("duplicate_of:") for f in flags_b))

    def test_missing_image(self):
        checks, flags = ri.check_image(Path("no_such_image.png"), {})
        self.assertFalse(checks["exists"])
        self.assertIn("missing", flags)


class TestReviewFlow(unittest.TestCase):
    def test_review_writes_json_and_table(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, base, ep = make_episode(tmp)
            for i in range(1, 4):
                make_image(ep / f"scene_{i:02d}.png", "180x320", "0x204060")
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = ri.main(["--episode", "1"], base_dir=base)
            review = json.loads(
                (ep / "episode_01_image_review.json").read_text(encoding="utf-8"))
        self.assertEqual(code, 0)
        self.assertEqual(len(review), 3)
        self.assertTrue(all(not e["approved"] for e in review))
        self.assertIn("IMAGE REVIEW", buf.getvalue())
        self.assertIn("(1, 1) -> 1", buf.getvalue())

    def test_approve_all(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, base, ep = make_episode(tmp)
            for i in range(1, 4):
                make_image(ep / f"scene_{i:02d}.png", "180x320", "0x204060")
            ri.main(["--episode", "1"], base_dir=base)
            ri.main(["--episode", "1", "--approve"], base_dir=base)
            review = json.loads(
                (ep / "episode_01_image_review.json").read_text(encoding="utf-8"))
        self.assertTrue(all(e["approved"] for e in review))
        self.assertTrue(all(e["approved_at"] for e in review))

    def test_approve_specific(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, base, ep = make_episode(tmp)
            for i in range(1, 4):
                make_image(ep / f"scene_{i:02d}.png", "180x320", "0x204060")
            ri.main(["--episode", "1"], base_dir=base)
            ri.main(["--episode", "1", "--approve", "2"], base_dir=base)
            review = json.loads(
                (ep / "episode_01_image_review.json").read_text(encoding="utf-8"))
        self.assertEqual([e["approved"] for e in review], [False, True, False])

    def test_regenerate_calls_subprocess_and_resets_approval(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, base, ep = make_episode(tmp)
            for i in range(1, 4):
                make_image(ep / f"scene_{i:02d}.png", "180x320", "0x204060")
            ri.main(["--episode", "1", "--approve"], base_dir=base)
            with mock.patch.object(ri, "check_image",
                                   return_value=({"exists": True}, [])), \
                 mock.patch.object(ri, "build_contact_sheet", return_value=None), \
                 mock.patch.object(ri.subprocess, "run") as run:
                run.return_value = mock.Mock(returncode=0)
                ri.main(["--episode", "1", "--regenerate", "2"], base_dir=base)
            cmd = run.call_args.args[0]
            self.assertIn("generate_images.py", cmd)
            self.assertIn("--force", cmd)
            self.assertIn("2", cmd)
            review = json.loads(
                (ep / "episode_01_image_review.json").read_text(encoding="utf-8"))
        self.assertEqual([e["approved"] for e in review], [True, False, True])

    def test_approve_bare_skips_hard_failures(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, base, ep = make_episode(tmp, count=3)
            for i in (1, 2, 3):
                make_image(ep / f"scene_{i:02d}.png", "180x320", "0x204060")
            # Scene 2 is missing -> hard failure; scene 3 is black -> soft flag.
            (ep / "scene_02.png").unlink()
            make_image(ep / "scene_03.png", "180x320", "black")
            buf = io.StringIO()
            with redirect_stdout(buf):
                ri.main(["--episode", "1", "--approve"], base_dir=base)
            review = json.loads(
                (ep / "episode_01_image_review.json").read_text(encoding="utf-8"))
        self.assertEqual([e["approved"] for e in review], [True, False, True])
        self.assertIn("SKIP 2", buf.getvalue())
        self.assertIn("missing", buf.getvalue())

    def test_approve_bare_allows_soft_flags(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, base, ep = make_episode(tmp, count=2)
            make_image(ep / "scene_01.png", "180x320", "black")  # blank_or_flat
            make_image(ep / "scene_02.png", "180x320", "0x204060")
            ri.main(["--episode", "1", "--approve"], base_dir=base)
            review = json.loads(
                (ep / "episode_01_image_review.json").read_text(encoding="utf-8"))
        self.assertTrue(all(e["approved"] for e in review))

    def test_contact_sheet_grid_positions_by_pixel(self):
        """7 distinctly coloured tiles land in the right cells; padding is black."""
        # (name, expected RGB at centre)
        colours = [("red", (255, 0, 0)), ("green", (0, 255, 0)),
                   ("blue", (0, 0, 255)), ("yellow", (255, 255, 0)),
                   ("cyan", (0, 255, 255)), ("magenta", (255, 0, 255)),
                   ("white", (255, 255, 255))]
        ffmpeg_colours = ["0xFF0000", "0x00FF00", "0x0000FF", "0xFFFF00",
                          "0x00FFFF", "0xFF00FF", "0xFFFFFF"]
        with tempfile.TemporaryDirectory() as tmp:
            root, base, ep = make_episode(tmp, count=7)
            for i, colour in enumerate(ffmpeg_colours, 1):
                make_image(ep / f"scene_{i:02d}.png", "180x320", colour)
            ri.main(["--episode", "1"], base_dir=base)
            sheet = ep / "episode_01_contact_sheet.jpg"
            self.assertEqual(ri.probe_stream(sheet),
                             (ri.GRID_COLS * ri.THUMB_W, 2 * ri.THUMB_H))

            def sample(x, y):
                r = subprocess.run(
                    ["ffmpeg", "-v", "error", "-i", str(sheet),
                     "-vf", f"format=rgb24,crop=w=1:h=1:x={x}:y={y}",
                     "-pix_fmt", "rgb24", "-f", "rawvideo", "-"],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                return tuple(r.stdout[:3])

            sampled = []
            for i, (name, expected) in enumerate(colours):
                row, col = divmod(i, ri.GRID_COLS)
                x = col * ri.THUMB_W + ri.THUMB_W // 2
                y = row * ri.THUMB_H + ri.THUMB_H // 2
                sampled.append((name, expected, (x, y), sample(x, y)))
            px = 3 * ri.THUMB_W + ri.THUMB_W // 2
            py = ri.THUMB_H + ri.THUMB_H // 2
            pad_rgb = sample(px, py)
        print("\nA1 sampled tile centres:")
        for name, expected, xy, rgb in sampled:
            print(f"  {name:<7} expected {expected} at {xy} -> RGB {rgb}")
        print(f"  padded cell at ({px},{py}) -> RGB {pad_rgb}")
        for name, expected, xy, rgb in sampled:
            self.assertEqual(len(rgb), 3, f"no pixel sampled for {name}")
            for got, want in zip(rgb, expected):
                self.assertLess(abs(got - want), 25,
                                f"{name}: expected {expected}, got {rgb} at {xy}")
        self.assertLess(max(pad_rgb), 20, f"padded cell not black: {pad_rgb}")


if __name__ == "__main__":
    unittest.main()

