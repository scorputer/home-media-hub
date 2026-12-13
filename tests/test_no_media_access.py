"""Guard-rail test: the application code must never use Arlo media features.

This is a *static* check. It reads every ``.py`` file under ``src/`` and
uses Python's ``ast`` (abstract syntax tree) module to find every
attribute access such as ``camera.last_video``. If any of them use a name
from the deny-list below, the test fails and names the file and line.

Why: the project promise is "status only, never recordings". This test
keeps that promise true as the code grows, even if a future change is made
by someone who doesn't know about it.
"""

import ast
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parents[1] / "src"

# pyaarlo members that list, fetch, download or stream recordings/images.
FORBIDDEN_ATTRIBUTES = {
    "last_video", "last_video_url", "last_video_thumbnail_url",
    "last_image", "last_image_from_cache", "last_capture",
    "videos", "videos_for", "snapshot_for", "ml",
    "update_media", "update_last_image",
    "download_video", "download_thumbnail", "video_url", "image_url",
    "stream_video", "get_stream", "start_stream", "get_snapshot",
    "request_snapshot", "request_idle_snapshot", "get_video",
    # The SmartHub's local-storage media library and RATLS (its tunnel for
    # playing recordings off the USB key). pyaarlo only uses these if asked.
    "build_media_library", "build_ratls", "ratls", "keep_ratls_open",
}


def find_forbidden_uses(source_dir):
    """Return ``"file:line name"`` strings for every forbidden attribute access."""
    problems = []
    for path in sorted(source_dir.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and node.attr in FORBIDDEN_ATTRIBUTES:
                problems.append(f"{path.relative_to(source_dir)}:{node.lineno} {node.attr}")
    return problems


def test_application_code_never_uses_media_features():
    assert find_forbidden_uses(SRC_DIR) == []


def test_the_checker_itself_detects_violations(tmp_path):
    # Prove the guard works, so a passing result above actually means something.
    (tmp_path / "bad.py").write_text("def f(cam):\n    return cam.last_video\n")
    assert find_forbidden_uses(tmp_path) == ["bad.py:2 last_video"]
