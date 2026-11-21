#!/usr/bin/env python3
"""
Script-driven image prompts — Ashes of the Chosen (Phase B, Brief 008).

Reads an episode's own script through generate_voice.parse_script (the single
parser in the project) and writes one prompt per image to render. The number
and names of images follow make_placeholders.py / assemble_video.py: scene 1
gets scene_01a.png and scene_01b.png, every other scene gets scene_NN.png.
"""

import argparse
import json
import logging
import os
import re
import sys
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import generate_voice
import try_cloudflare_image as cf

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S"
)
logger = logging.getLogger("generate_prompts")

REPO_ROOT = Path(__file__).resolve().parent
DEFAULT_OUTPUT_DIR = Path(os.environ.get("EPISODE_OUTPUT_DIR", "./ashes-of-the-chosen"))
DEFAULT_WIDTH = 720
DEFAULT_HEIGHT = 1280
MAX_REFERENCES = 4
REFERENCE_PHRASE = "same face and same hairstyle as the reference images"
DEFAULT_IMAGES_PER_SCENE = 2

# First explicit shot type wins. Ordered so "over-the-shoulder" is matched
# before the bare "shoulder", etc.
SHOT_PATTERNS = [
    ("over-the-shoulder", r"over[- ]the[- ]shoulder"),
    ("medium close-up", r"medium close[- ]?up"),
    ("close-up", r"close[- ]?up|close shot|extreme close"),
    ("low angle", r"low[- ]angle"),
    ("high angle", r"high[- ]angle"),
    ("wide", r"\bwide\b|establishing shot|long shot"),
    ("two-shot", r"two[- ]shot"),
    ("profile", r"profile shot|side profile"),
]
VISUAL_DIRECTIVE_RE = re.compile(r"\(\s*visual\s*:?(.*?)\)", re.IGNORECASE | re.DOTALL)
FALLBACK_SHOTS = ("Close-up", "Wide")


def load_json(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def get_visual_note(scene):
    """Recovers the (Visual: ...) note that M2 strips out of scene['text']."""
    # parse_script strips the directive from `text` but keeps the rest. Prefer
    # the raw script line when available; fall back to any directive left in
    # the scene text (for tests that build scene dicts directly).
    raw = scene.get("raw_body") or scene.get("text") or ""
    notes = [m.group(1).strip() for m in VISUAL_DIRECTIVE_RE.finditer(raw) if m.group(1).strip()]
    return " ".join(notes)


def load_visual_notes(script_path):
    """
    Returns {scene_number: visual note} read from the script file directly.

    M2's parse_script removes directives from its scene dicts, so the raw file
    is the only place they survive. This is a note extractor, not a second
    scene parser: scene boundaries still come from M2.
    """
    text = Path(script_path).read_text(encoding="utf-8-sig")
    notes = {}
    for match in re.finditer(
        r"\[\s*SCENE\s*(\d+)[^\]]*\](.*?)(?=\[\s*SCENE\s*\d+|\Z)",
        text, re.IGNORECASE | re.DOTALL
    ):
        number = int(match.group(1))
        body = match.group(2)
        found = [m.group(1).strip() for m in VISUAL_DIRECTIVE_RE.finditer(body)
                 if m.group(1).strip()]
        if found:
            notes[number] = " ".join(found)
    return notes


def shot_from_visual(note):
    """Returns the shot type named in the Visual note, or None.

    The matched substring is returned with the note's original casing so the
    prompt reads the way the writer wrote it ("Close-up", "WIDE", ...).
    """
    if not note:
        return None
    for label, pattern in SHOT_PATTERNS:
        match = re.search(pattern, note, re.IGNORECASE)
        if match:
            return match.group(0).strip()
    return None


def fallback_shot(names, image_index):
    """Shot when the Visual note names none.

    No character -> Wide shot; two or more -> Medium shot; one character ->
    Close-up for image a (index 0), Medium shot for image b (index 1+).
    """
    if not names:
        return "Wide shot"
    if len(names) >= 2:
        return "Medium shot"
    return "Close-up" if image_index == 0 else "Medium shot"


def strip_not_prefixes(style_line):
    """
    Removes every sentence that starts with 'Not ' from the style line.

    The model has no negative prompt; naming what a thing is not pulls it
    toward that thing. Returns (cleaned_line, dropped_sentences).
    """
    if not style_line:
        return "", []
    sentences = re.split(r"(?<=[.!?])\s+", style_line.strip())
    kept, dropped = [], []
    for sentence in sentences:
        if sentence.strip().lower().startswith("not "):
            dropped.append(sentence.strip())
        else:
            kept.append(sentence.strip())
    return " ".join(s for s in kept if s), dropped


def character_names(scene_text, visual_note, cards_data):
    """
    Character ids present in a scene, in card-file order.

    Matches the card key (ADA, ZION, ...) and the full name, case-insensitively,
    on word boundaries. '_usage_note' and other metadata keys are excluded.
    """
    haystack = f"{scene_text or ''} {visual_note or ''}".lower()
    cards = cards_data.get("character_cards", {})
    present = []
    for key, card in cards.items():
        if key.startswith("_") or not isinstance(card, dict):
            continue
        names = [key.replace("_", " "), key.lower()]
        full = card.get("full_name")
        if isinstance(full, str) and full.strip():
            names.append(full.strip().lower())
        # "ADAEZE (ADA) OKAFOR" -> also match the short name in parentheses.
        paren = re.findall(r"\(([^)]+)\)", full or "")
        names.extend(p.strip().lower() for p in paren)
        if any(re.search(r"\b" + re.escape(n) + r"\b", haystack) for n in names if n):
            present.append(key)
    return present


def load_overrides(ep_dir):
    """Reads episode_NN_prompt_overrides.json, or {} when absent/invalid."""
    path = ep_dir / f"episode_{ep_dir.name.split('-')[-1]}_prompt_overrides.json"
    if not path.exists():
        return {}
    try:
        data = load_json(path)
        return data if isinstance(data, dict) else {}
    except Exception as e:
        logger.warning(f"Could not read prompt overrides {path.name}: {type(e).__name__}")
        return {}


def character_text(cards_data, names, overrides=None):
    """Verbatim card text + mandatory_always for each present character.

    A per-episode character_text override replaces the card text; the card's
    mandatory_always line is still appended.
    """
    cards = cards_data.get("character_cards", {})
    overrides = overrides or {}
    parts = []
    for name in names:
        card = cards.get(name, {})
        replacement = overrides.get(name)
        if isinstance(replacement, str) and replacement.strip():
            parts.append(replacement.strip())
        else:
            value = card.get("image_prompt_card")
            if isinstance(value, str) and value.strip():
                parts.append(value.strip())
        mandatory = card.get("mandatory_always")
        if isinstance(mandatory, str) and mandatory.strip():
            parts.append(mandatory.strip())
    return parts


def find_references(names, repo_root=None, reference_folder=None):
    """Reference paths in contiguous per-character blocks, capped at 4 total.

    Files in assets/characters/<lowercase name>/[subfolder] matching
    ref_*.jpg/.jpeg/.png, sorted by name. At most MAX_REFERENCES in total,
    split evenly with the remainder going to the first character. Returns
    (paths, per_character) where per_character maps name -> list of paths.
    reference_folder optionally selects a subfolder per character; a missing
    subfolder falls back to the base folder with a warning.
    """
    root = Path(repo_root) if repo_root else REPO_ROOT
    reference_folder = reference_folder or {}
    per_character = {}
    for name in names:
        base_folder = root / "assets" / "characters" / name.lower()
        sub = reference_folder.get(name)
        folder = base_folder / str(sub) if sub else base_folder
        if sub and not folder.is_dir():
            logger.warning(f"No reference subfolder {folder} for {name}; "
                           f"falling back to {base_folder}.")
            folder = base_folder
        if not folder.is_dir():
            logger.warning(f"No reference folder for {name}: {folder}. Continuing without it.")
            per_character[name] = []
            continue
        files = sorted(
            p for p in folder.iterdir()
            if p.is_file() and p.name.lower().startswith("ref_")
            and p.suffix.lower() in (".jpg", ".jpeg", ".png")
        )
        if not files:
            logger.warning(f"No ref_* images in {folder}. Continuing without references.")
        per_character[name] = files

    # Allocate the 4 slots only among characters that actually have files.
    # A character with no references must not consume half the budget.
    for name in names:
        if not per_character.get(name):
            logger.warning(f"No reference files for {name}; it gets no reference slot.")
    eligible = [name for name in names if per_character.get(name)]
    n = len(eligible)
    if n == 0:
        # Clear any partial lists so no mapping sentence can be produced.
        for name in per_character:
            per_character[name] = []
        return [], per_character
    base_each = MAX_REFERENCES // n
    remainder = MAX_REFERENCES % n
    paths = []
    for i, name in enumerate(eligible):
        allowance = base_each + (1 if i < remainder else 0)
        chosen = per_character[name][:allowance]
        per_character[name] = chosen
        paths.extend(chosen)
        # Characters without files keep an empty list (no mapping entry).
    for name in per_character:
        if name not in eligible:
            per_character[name] = []
    return paths, per_character


def reference_sentence(per_character):
    """Indexed mapping sentence using Cloudflare's zero-based input_image_N."""
    parts = []
    index = 0
    for name, files in per_character.items():
        if not files:
            logger.warning(f"No reference files for {name}; no mapping sentence entry.")
            continue
        first = index
        index += len(files)
        last = index - 1
        if first == last:
            parts.append(f"{name.title()} looks like image {first}")
        else:
            parts.append(f"{name.title()} looks like images {first} to {last}")
    if not parts:
        return None
    return "; ".join(parts) + "."


def image_plan(scene_number, images_per_scene=DEFAULT_IMAGES_PER_SCENE):
    """Returns [(image_label, file_name), ...] for one scene, per M4 contract.

    assemble_video.find_scene_images() accepts scene_NN[a-z].png for any scene,
    so 1 or 2 images per scene both work. With 2, labels are 1a/1b, 2a/2b, ...
    """
    if images_per_scene == 1:
        return [(f"{scene_number}", f"scene_{scene_number:02d}.png")]
    return [(f"{scene_number}a", f"scene_{scene_number:02d}a.png"),
            (f"{scene_number}b", f"scene_{scene_number:02d}b.png")]


def build_prompt(shot, character_parts, visual_note, mood_words, style_line,
                 references, reference_sentence=None):
    """Assembles the prompt in the order required by the brief."""
    parts = [shot] if shot else []
    parts.extend(character_parts)
    if visual_note:
        parts.append(visual_note.strip())
    if mood_words:
        parts.append(mood_words.strip())
    if style_line:
        parts.append(style_line.strip())
    if references:
        parts.append(reference_sentence or REFERENCE_PHRASE)

    prompt = ""
    for part in parts:
        if not part:
            continue
        if not prompt:
            prompt = part
        elif prompt.endswith((".", "!", "?", ";", ":")):
            prompt = f"{prompt} {part}"
        else:
            prompt = f"{prompt}. {part}"
    return prompt


def load_mood_words(mood, repo_root=None):
    """prompt_text from mood_templates.json for a scene mood, or ''."""
    root = Path(repo_root) if repo_root else REPO_ROOT
    path = root / "mood_templates.json"
    if not path.exists():
        return ""
    try:
        data = load_json(path)
    except Exception as e:
        logger.warning(f"Could not read mood_templates.json: {type(e).__name__}")
        return ""
    entry = data.get("moods", {}).get(mood, {})
    words = entry.get("prompt_text", "") if isinstance(entry, dict) else ""
    return words.strip() if isinstance(words, str) else ""


def generate_prompts(episode, output_dir=None, repo_root=None, verbose=False,
                     images_per_scene=DEFAULT_IMAGES_PER_SCENE):
    """Builds the prompts JSON for an episode. Returns (entries, dropped_sentences)."""
    root = Path(repo_root) if repo_root else REPO_ROOT
    base = Path(output_dir) if output_dir else (root / DEFAULT_OUTPUT_DIR)
    ep_str = f"{episode:02d}"
    ep_dir = base / f"episode-{ep_str}"
    script_path = ep_dir / f"episode_{ep_str}_script.txt"

    scenes = generate_voice.parse_script(str(script_path))
    notes = load_visual_notes(script_path)
    cards_data = load_json(root / "character_cards.json")
    config_data = load_json(root / "series_config.json")
    overrides = load_overrides(ep_dir)
    char_overrides = overrides.get("character_text", {}) or {}
    scene_overrides = overrides.get("scenes", {}) or {}
    ref_folder = overrides.get("reference_folder", {}) or {}
    raw_style = cf.get_style_line(config_data)
    style_line, dropped = strip_not_prefixes(raw_style)
    if dropped:
        logger.info(f"Dropped {len(dropped)} 'Not ' sentence(s) from style line: "
                    + " | ".join(dropped))

    entries = []
    for scene in scenes:
        number = int(scene["scene_number"])
        visual_note = notes.get(number, get_visual_note(scene))
        names = character_names(scene.get("text", ""), visual_note, cards_data)
        card_parts = character_text(cards_data, names, overrides=char_overrides)
        refs, per_character = (find_references(names, repo_root=root,
                                               reference_folder=ref_folder)
                               if names else ([], {}))
        ref_sentence = reference_sentence(per_character) if refs else None
        mood = scene.get("mood", "")
        scene_ov = scene_overrides.get(str(number), {}) or {}
        if "mood" in scene_ov:
            mood = scene_ov["mood"]
        mood_words = load_mood_words(mood, repo_root=root) if mood else ""
        named_shot = shot_from_visual(visual_note)

        plan = image_plan(number, images_per_scene=images_per_scene)
        for index, (label, file_name) in enumerate(plan):
            shot = named_shot or scene_ov.get("shot") or fallback_shot(names, index)
            prompt = build_prompt(shot, card_parts, visual_note, mood_words,
                                  style_line, refs, ref_sentence)
            entries.append({
                "scene": number,
                "image_label": label,
                "file_name": file_name,
                "width": DEFAULT_WIDTH,
                "height": DEFAULT_HEIGHT,
                "prompt": prompt,
                "reference_paths": [str(p) for p in refs],
                "characters": names,
                "source_visual_note": visual_note,
            })

    ep_dir.mkdir(parents=True, exist_ok=True)
    out_path = ep_dir / f"episode_{ep_str}_image_prompts.json"
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(entries, f, indent=2, ensure_ascii=False)
    logger.info(f"Wrote {len(entries)} image prompts to {out_path}")
    return entries, dropped


MAX_PROMPT_LENGTH = 1800
SHOT_START_RE = re.compile(
    r"^(close[- ]?up|wide|medium|over[- ]the[- ]shoulder|low[- ]angle|"
    r"high[- ]angle|two[- ]shot|profile|establishing|long shot|extreme close)",
    re.IGNORECASE,
)
MAPPING_INDEX_RE = re.compile(r"\bimage[s]?\s+(\d+)(?:\s+to\s+(\d+))?", re.IGNORECASE)


def lint_prompts(entries):
    """Checks every prompt against the quality rules.

    Returns (results, all_pass) where results is a list of
    (label, rule, passed, detail). Rules are checked per prompt.
    """
    rules = [
        "starts_with_shot",
        "no_not_sentence",
        "no_brackets",
        "no_duplicate_sentence",
        "length_le_1800",
        "zero_refs_no_mapping",
        "mapping_indices_valid",
        "ada_has_scar",
    ]
    results = []
    for e in entries:
        label = f"{e['scene']}/{e['image_label']}"
        prompt = e.get("prompt", "")
        refs = len(e.get("reference_paths", []))

        # 1. starts with a shot type
        ok = bool(SHOT_START_RE.match(prompt.strip()))
        results.append((label, rules[0], ok, prompt[:40]))

        # 2. no sentence starts with "Not "
        sentences = re.split(r"(?<=[.!?])\s+", prompt)
        bad = [s for s in sentences if s.strip().lower().startswith("not ")]
        results.append((label, rules[1], not bad, " | ".join(bad[:2])))

        # 3. no square brackets
        ok = "[" not in prompt and "]" not in prompt
        results.append((label, rules[2], ok, "brackets found" if not ok else ""))

        # 4. no duplicated sentence within one prompt
        cleaned = [s.strip().lower() for s in sentences if s.strip()]
        dupes = sorted({s for s in cleaned if cleaned.count(s) > 1})
        results.append((label, rules[3], not dupes, " | ".join(dupes[:2])))

        # 5. length <= 1800
        results.append((label, rules[4], len(prompt) <= MAX_PROMPT_LENGTH,
                        f"{len(prompt)} chars"))

        # 6. zero refs -> no mapping sentence and no word "reference"
        has_mapping = bool(MAPPING_INDEX_RE.search(prompt))
        mentions_ref = "reference" in prompt.lower()
        ok = not (refs == 0 and (has_mapping or mentions_ref))
        detail = "" if ok else f"refs=0 mapping={has_mapping} word={mentions_ref}"
        results.append((label, rules[5], ok, detail))

        # 7. every mapping index < number of references
        indices = []
        for m in MAPPING_INDEX_RE.finditer(prompt):
            indices.append(int(m.group(1)))
            if m.group(2):
                indices.append(int(m.group(2)))
        bad_idx = [i for i in indices if i >= refs]
        results.append((label, rules[6], not bad_idx,
                        f"refs={refs} indices={sorted(set(indices))}"))

        # 8. prompt containing Ada's text also contains the scar sentence
        ada_text = "young nigerian woman" in prompt.lower()
        scar = "MANDATORY IN EVERY IMAGE: small scar above left eyebrow."
        ok = not ada_text or scar in prompt
        results.append((label, rules[7], ok, "Ada" if ada_text else ""))

    all_pass = all(passed for _, _, passed, _ in results)
    return results, all_pass


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Build image prompts from an episode script")
    parser.add_argument("--episode", type=int, required=True)
    parser.add_argument("--scene", type=int, default=None, help="Only this scene number")
    parser.add_argument("--images-per-scene", type=int, choices=(1, 2),
                        default=DEFAULT_IMAGES_PER_SCENE,
                        help="Images per scene (default 2; labels 1a,1b,2a,2b...)")
    parser.add_argument("--lint", action="store_true",
                        help="Check prompt quality rules; print PASS/FAIL, exit 1 on any FAIL")
    parser.add_argument("--print", dest="print_prompts", action="store_true",
                        help="Print every prompt as text")
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    try:
        entries, dropped = generate_prompts(args.episode,
                                            images_per_scene=args.images_per_scene)
    except Exception as e:
        logger.error(f"Could not build prompts: {type(e).__name__}: {e}")
        return 1

    if args.scene is not None:
        entries = [e for e in entries if e["scene"] == args.scene]

    if args.lint:
        results, all_pass = lint_prompts(entries)
        for label, rule, passed, detail in results:
            status = "PASS" if passed else "FAIL"
            suffix = f"  [{detail}]" if detail and not passed else ""
            print(f"{status}  {label:<6} {rule}{suffix}")
        total = len(results)
        fails = sum(1 for _, _, p, _ in results if not p)
        print(f"\nLint: {total - fails}/{total} checks pass, {fails} FAIL.")
        return 0 if all_pass else 1

    if args.print_prompts:
        for e in entries:
            print(f"\n=== Scene {e['scene']} / image {e['image_label']} "
                  f"({e['file_name']}) ===")
            print(f"characters : {', '.join(e['characters']) or '(none)'}")
            print(f"references : {len(e['reference_paths'])}")
            print(f"prompt     : {e['prompt']}")
    else:
        print(f"Wrote {len(entries)} prompt(s) for episode {args.episode:02d}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
