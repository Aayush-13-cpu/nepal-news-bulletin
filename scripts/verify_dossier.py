#!/usr/bin/env python3
"""Deterministic dossier integrity checker; standard library only."""
import hashlib, json, re, sys
from pathlib import Path

def nonempty(value): return isinstance(value, str) and bool(value.strip())
def load(path, errors):
    try:
        with path.open(encoding="utf-8") as f: return json.load(f)
    except FileNotFoundError: errors.append(f"missing required file: {path}")
    except (OSError, json.JSONDecodeError) as exc: errors.append(f"invalid JSON in {path}: {exc}")
def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1048576), b""): h.update(block)
    return h.hexdigest()
DAILY_SCHEMA = Path(__file__).resolve().parent.parent / "news_24h/sources/segments_schema.json"
ASSETS = (("documents", "documents", "doc"), ("images", "images", "img"), ("clips", "clips", "clip"))
VISUALS = {"BROLL_CLIP": "clip", "IMAGE_PAN": "img", "DOCUMENT_HIGHLIGHT": "doc", "DATA_CARD": None, "SEGMENT_BUMPER": None}
AUDIO_CUES = ("intro_sting", "segment_sting", "bed_neutral", "bed_urgent", "bed_sports", "outro_sting")
BEAT_KEYS = ("beat_id", "segment", "scope", "story_id", "narration_text_ne", "estimated_duration_sec", "visual_type", "asset_ref",
             "lower_third_title_ne", "lower_third_source_ne", "audio_cue")
def worded(value): return isinstance(value, str) and re.search(r"[A-Za-zऀ-ॿ]", value) is not None   # English since 2026-12-28, Nepali before
REPEAT_OVERLAP, REPEAT_CONTAINED, REPEAT_MIN_WORDS = 0.6, 0.9, 15   # 2026-12-01..07 bulletins: different stories reached 0.60 only on 1-sentence boilerplate beats
# and 0.52 on templated earnings stories (Veeva / PagerDuty), whose shorter-beat containment reached 0.78 (so 0.9 catches a retelling with extra detail); shortcut: word overlap misses a retold story in other words, add entity/number matching if one slips through
def repeated_stories(board):
    """The same story told twice in one bulletin: two non-adjacent story beats (a story's own beats sit next to each other)
    that reuse a lower-third title or share at least REPEAT_OVERLAP of their content words."""
    beats = [(i, b) for i, b in enumerate(board) if isinstance(b, dict) and b.get("segment") not in ("open", "close")
             and b.get("visual_type") != "SEGMENT_BUMPER" and isinstance(b.get("narration_text_ne"), str)]
    words = {i: {w for w in re.findall(r"[a-zऀ-ॿ]+", b["narration_text_ne"].lower()) if len(w) > 3} for i, b in beats}
    found = []
    for n, (i, a) in enumerate(beats):
        for j, b in beats[n + 1:]:
            if j - i == 1 or (a.get("story_id") and all(board[k].get("story_id") == a["story_id"] for k in range(i, j + 1))): continue   # one story's own run of beats (the focus has 3-4)
            shared = len(words[i] & words[j])
            overlap, contained = shared / max(1, len(words[i] | words[j])), shared / max(1, min(len(words[i]), len(words[j])))
            if a.get("lower_third_title_ne") == b.get("lower_third_title_ne") or (min(len(words[i]), len(words[j])) >= REPEAT_MIN_WORDS and (overlap >= REPEAT_OVERLAP or contained >= REPEAT_CONTAINED)):
                found.append(f"repeated story in one bulletin: {a.get('beat_id')} and {b.get('beat_id')} ({a.get('lower_third_title_ne')!r} / {b.get('lower_third_title_ne')!r}, {overlap:.0%} shared words); tell it once")
    return found
ROLES, VALUE_KINDS = ("lead", "focus", "recap"), ("why", "compare", "primary", "data", "context")
MAX_STORIES, MAX_SPORTS, MAX_NATIONAL, MIN_VALUE_SHARE, SECONDS = 16, 4, 0.4, 0.8, (480, 900)
VICTIMS = re.compile(r"मृत्यु भए|मृत्यु भयो|ज्यान गयो|घाइते|शव|हत्या|बलात्कार|मारिए|\bkill(?:s|ed|ing)\b|\binjur(?:e[sd]?|ing)\b|\bshootings?\b|\bwounded\b|\bdied\b|\bdead\b|\bdeaths?\b|\bbodies\b|\bmurder|\brap(?:e|ed|ist)\b", re.I)
DISCLOSURE = "artificial intelligence (AI) voice"
MAX_FOOTAGE, MAX_OUTLET_VISUALS = 0.40, 0.60   # share of airtime
SENTENCE_END = re.compile(r"(?<=[।?!])\s+|(?<=[A-Za-z0-9%)\"'’”]\.)\s+|(?<=[.?!][\"”])\s+")   # one split for desk, voice, captions
def sentence_count(text): return len([s for s in SENTENCE_END.split(text.strip()) if s.strip()])
def programme_checks(board, stories):
    """The professional running order (SKILL.md, used once a storyboard marks roles): 4-headline open, lead story by
    news_value, caps, original value per story, recap, AI disclosure, length, no victim pictures."""
    errors, beats = [], [b for b in board if isinstance(b, dict)]
    by_story = {}
    for b in beats:
        if b.get("role") not in (None, *ROLES): errors.append(f"{b.get('beat_id')} unknown role {b.get('role')!r}")
        if b.get("value_kind") not in (None, *VALUE_KINDS): errors.append(f"{b.get('beat_id')} unknown value_kind {b.get('value_kind')!r}")
        if b.get("story_id"): by_story.setdefault(b["story_id"], []).append(b)
    if len(beats) < 4: return errors + ["programme needs an open, a lead story, a recap and a close"]
    if sentence_count(beats[0].get("narration_text_ne", "")) != 5: errors.append("BEAT_01 must be one greeting sentence plus exactly 4 headline sentences")
    if beats[1].get("role") != "lead" or not beats[1].get("story_id"): errors.append("the lead story (role: lead) must follow BEAT_01 directly")
    elif stories:
        lead, best = stories.get(beats[1]["story_id"], {}).get("news_value"), max((stories.get(s, {}).get("news_value", -99) for s in by_story), default=None)
        if lead is not None and best is not None and lead < best: errors.append(f"lead story {beats[1]['story_id']} has news_value {lead}, below the day's highest {best}")
    if beats[-2].get("role") != "recap": errors.append("the second-last beat must be the recap (role: recap)")
    if beats[-1].get("segment") != "close" or DISCLOSURE not in beats[-1].get("narration_text_ne", ""): errors.append("the close must carry the AI-voice disclosure sentence")
    meta = lambda s: {"segment": by_story[s][0].get("segment"), "scope": by_story[s][0].get("scope"), **stories.get(s, {})}
    if len(by_story) > MAX_STORIES: errors.append(f"{len(by_story)} stories; at most {MAX_STORIES}")
    if sum(meta(s).get("segment") == "sports" for s in by_story) > MAX_SPORTS: errors.append(f"more than {MAX_SPORTS} sports stories")
    if by_story and sum(meta(s).get("scope") == "national" for s in by_story) / len(by_story) > MAX_NATIONAL: errors.append(f"Nepal stories exceed {MAX_NATIONAL:.0%}")
    valued = {s for s, bs in by_story.items() if any(b.get("value_kind") for b in bs)}
    for role in ("lead", "focus"):
        missing = {s for s, bs in by_story.items() if any(b.get("role") == role for b in bs)} - valued
        if missing: errors.append(f"{role} story {', '.join(sorted(missing))} needs a value_kind line")
    if by_story and len(valued) / len(by_story) < MIN_VALUE_SHARE: errors.append(f"only {len(valued)}/{len(by_story)} stories carry a value_kind line; need {MIN_VALUE_SHARE:.0%}")
    focus = [b for b in beats if b.get("role") == "focus"]
    if focus and not 3 <= len(focus) <= 4: errors.append(f"the focus story needs 3-4 beats, has {len(focus)}")
    total = sum(b.get("estimated_duration_sec", 0) for b in beats if type(b.get("estimated_duration_sec")) in (int, float))
    if not SECONDS[0] <= total <= SECONDS[1]: errors.append(f"estimated length {total:.0f}s outside {SECONDS[0]}-{SECONDS[1]}s")
    for s, bs in by_story.items():
        if VICTIMS.search(" ".join(b.get("narration_text_ne", "") + " " + b.get("lower_third_title_ne", "") for b in bs)):
            shown = [b["beat_id"] for b in bs if b.get("visual_type") in ("IMAGE_PAN", "BROLL_CLIP")]
            if shown: errors.append(f"story {s} reports casualties: use DATA_CARD, not a photo/clip ({', '.join(shown)})")
    return errors
def verify_daily(root, full):
    """Daily news dossier: asset hashes always; with full=True also the Phase 2 storyboard contract and narration script."""
    errors, ids = [], {}
    for folder, key, prefix in ASSETS:
        path = root / folder / "manifest.json"
        if not path.exists(): continue
        manifest = load(path, errors)
        rows = manifest.get(key) if isinstance(manifest, dict) else None
        if manifest is not None and not isinstance(rows, list): errors.append(f"{folder}/manifest.json must be an object with a {key} array"); continue
        for i, row in enumerate(rows or []):
            label = f"{folder}[{i}]"
            asset_id, name = row.get(f"{prefix}_id") if isinstance(row, dict) else None, row.get("filename") if isinstance(row, dict) else None
            if not nonempty(asset_id) or not nonempty(name) or not nonempty(row.get("sha256")): errors.append(f"{label} needs {prefix}_id, filename and sha256"); continue
            if asset_id in ids: errors.append(f"duplicate asset id: {asset_id}")
            ids[asset_id] = prefix
            asset = (root / folder / name).resolve()
            if not asset.is_relative_to((root / folder).resolve()): errors.append(f"{label} filename escapes {folder}/: {name}")
            elif not asset.is_file(): errors.append(f"missing asset for {asset_id}: {folder}/{name}")
            elif digest(asset).lower() != row["sha256"].lower(): errors.append(f"SHA-256 mismatch for {asset_id}")
    if full:
        schema = load(DAILY_SCHEMA, errors) or {}
        segments = set(schema.get("segments", {})) | {"open", "close"}
        board = load(root / "production/storyboard.json", errors)
        clip_contract = root / "facts/clip_matches.json"
        matches = load(clip_contract, errors) if clip_contract.exists() else None
        accepted = {(m.get("clip_id"), m.get("story_id")) for m in matches or [] if isinstance(m, dict) and m.get("decision") == "accepted"}
        beat_ids = []
        if board is not None and (not isinstance(board, list) or not board): errors.append("storyboard.json must be a non-empty JSON array")
        for i, beat in enumerate(board if isinstance(board, list) else []):
            label = f"storyboard[{i}]"
            if not isinstance(beat, dict): errors.append(f"{label} is not an object"); continue
            required_keys = BEAT_KEYS if clip_contract.exists() else tuple(k for k in BEAT_KEYS if k != "story_id")
            missing = [k for k in required_keys if k not in beat]
            if missing: errors.append(f"{label} missing keys: {', '.join(missing)}"); continue
            visual, ref = beat["visual_type"], beat["asset_ref"]
            if not isinstance(beat["beat_id"], str) or not re.fullmatch(r"BEAT_\d{2,}", beat["beat_id"]): errors.append(f"{label} beat_id must look like BEAT_01")
            elif beat["beat_id"] in beat_ids: errors.append(f"duplicate beat_id {beat['beat_id']}")
            else: beat_ids.append(beat["beat_id"])
            if beat["segment"] not in segments: errors.append(f"{label} unknown segment {beat['segment']!r}")
            if beat["scope"] not in ("national", "international") and not (beat["scope"] is None and visual == "SEGMENT_BUMPER"): errors.append(f"{label} invalid scope {beat['scope']!r}")
            if not worded(beat["narration_text_ne"]): errors.append(f"{label} narration_text_ne has no text")
            if not worded(beat["lower_third_title_ne"]): errors.append(f"{label} lower_third_title_ne has no text")
            if not isinstance(beat["lower_third_source_ne"], str): errors.append(f"{label} lower_third_source_ne must be a string")
            if beat["audio_cue"] not in AUDIO_CUES: errors.append(f"{label} audio_cue must be one of {', '.join(AUDIO_CUES)}")
            if type(beat["estimated_duration_sec"]) not in (int, float) or beat["estimated_duration_sec"] <= 0: errors.append(f"{label} estimated_duration_sec must be a positive number")
            if visual not in VISUALS: errors.append(f"{label} invalid visual_type {visual!r}")
            elif ref is None:
                if VISUALS[visual]: errors.append(f"{label} {visual} needs an asset_ref")
            elif ids.get(ref) is None: errors.append(f"{label} asset_ref {ref!r} not found in any manifest")
            elif VISUALS[visual] and ids[ref] != VISUALS[visual]: errors.append(f"{label} {visual} must reference a {VISUALS[visual]}_id, got {ref}")
            if clip_contract.exists():
                if visual == "SEGMENT_BUMPER" and beat.get("story_id") is not None: errors.append(f"{label} bumper story_id must be null")
                elif visual != "SEGMENT_BUMPER" and not nonempty(beat.get("story_id")): errors.append(f"{label} story_id is required by clip-matching contract")
                if visual == "BROLL_CLIP" and (ref, beat.get("story_id")) not in accepted: errors.append(f"{label} BROLL_CLIP is not an accepted clip for its story_id")
        if clip_contract.exists() and isinstance(board, list):
            total = sum(b.get("estimated_duration_sec", 0) for b in board if isinstance(b, dict) and type(b.get("estimated_duration_sec")) in (int, float))
            footage = sum(b.get("estimated_duration_sec", 0) for b in board if isinstance(b, dict) and b.get("visual_type") == "BROLL_CLIP")
            outlet_visuals = sum(b.get("estimated_duration_sec", 0) for b in board if isinstance(b, dict) and b.get("visual_type") in ("BROLL_CLIP", "IMAGE_PAN"))
            if total and footage / total > MAX_FOOTAGE: errors.append(f"third-party footage exceeds {MAX_FOOTAGE:.0%} of estimated duration")
            if total and outlet_visuals / total > MAX_OUTLET_VISUALS: errors.append(f"footage plus outlet photos exceeds {MAX_OUTLET_VISUALS:.0%} of estimated duration")
        if isinstance(board, list): errors += repeated_stories(board)
        if isinstance(board, list) and any(isinstance(b, dict) and "role" in b for b in board):   # the professional format; older boards keep the old contract
            facts = root / "facts/breaking_24h_segmented.json"
            data = load(facts, errors) if facts.exists() else {}
            stories = {s["story_id"]: {**s, "segment": b["segment"], "scope": b["scope"]} for b in (data or {}).get("buckets", []) for s in b.get("stories", [])}
            errors += programme_checks(board, stories)
        try:
            script = (root / "production/narration_script_ne.txt").read_text(encoding="utf-8")
        except OSError as exc:
            errors.append(f"cannot read narration script: {exc}"); script = None
        if script is not None:
            if not worded(script): errors.append("narration_script_ne.txt has no text")
            if re.search(r"https?://|www\.", script): errors.append("narration_script_ne.txt contains a URL")
            markers = re.findall(r"\[(BEAT_\d{2,})\]", script)
            if sorted(markers) != sorted(beat_ids): errors.append(f"narration [BEAT_xx] markers do not match storyboard beat_ids ({len(markers)} vs {len(beat_ids)})")
        try:
            if not worded((root / "DAILY_BRIEF_NE.md").read_text(encoding="utf-8")): errors.append("DAILY_BRIEF_NE.md has no text")
        except OSError as exc: errors.append(f"cannot read DAILY_BRIEF_NE.md: {exc}")
    if errors:
        print(f"FAIL: daily dossier check found {len(errors)} issue(s):"); print(*[f"- {e}" for e in errors], sep="\n"); return 1
    print(f"PASS: {root} — {len(ids)} hashed asset(s)" + (", storyboard contract valid." if full else " (assets only).")); return 0
def main(argv):
    if len(argv) == 4 and argv[1] == "--mode" and argv[2] in ("daily_news", "daily_assets"):
        return verify_daily(Path(argv[3]).resolve(), argv[2] == "daily_news")
    print("usage: verify_dossier.py --mode daily_news|daily_assets <dossier_dir>", file=sys.stderr); return 1
if __name__ == "__main__": raise SystemExit(main(sys.argv))
