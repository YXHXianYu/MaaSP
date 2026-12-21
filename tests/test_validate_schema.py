"""Unit tests for JSONC comment stripping in tools/validate_schema.py."""

from __future__ import annotations

import json

from validate_schema import strip_jsonc_comments


def test_strip_jsonc_comments_preserves_urls_and_strings() -> None:
    raw = """
    {
        // line comment
        "url": "https://github.com/YXHXianYu/MaaSP",
        "escaped": "quote \\" // not a comment /* nope */",
        /* multi-line
           block comment */
        "ok": true
    }
    """
    parsed = json.loads(strip_jsonc_comments(raw))
    assert parsed["url"] == "https://github.com/YXHXianYu/MaaSP"
    assert parsed["escaped"] == 'quote " // not a comment /* nope */'
    assert parsed["ok"] is True
