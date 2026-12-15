import pytest
import yaml

from nak.core import yamltext
from nak.core.errors import CoreError

TEXT = """# header comment
first:                    # first's comment
  event: stop
  script: first.py

second:
  event: stop
  script: second.py
  enabled: false          # keep this comment

# trailing comment
"""


def test_append_keeps_comments_and_other_entries():
    new = yamltext.append_entry(TEXT, "third", {"event": "stop", "script": "third.py", "agents": ["claude"]}, "a note")
    assert new.startswith(TEXT.rstrip("\n"))
    assert "# trailing comment" in new and "# a note" in new
    data = yaml.safe_load(new)
    assert data["third"] == {"event": "stop", "script": "third.py", "agents": ["claude"]}
    assert "agents: [claude]" in new


def test_append_to_empty_and_existing_name():
    assert yaml.safe_load(yamltext.append_entry("", "x", {"url": "https://e"})) == {"x": {"url": "https://e"}}
    with pytest.raises(CoreError) as e:
        yamltext.append_entry(TEXT, "first", {"event": "stop"})
    assert e.value.code == "exists"


def test_turn_off_adds_line_inside_the_block():
    new = yamltext.set_enabled(TEXT, "first", False)
    assert yaml.safe_load(new)["first"]["enabled"] is False
    assert "# first's comment" in new and "# header comment" in new
    lines = new.splitlines()
    assert lines[lines.index("  script: first.py") + 1] == "  enabled: false"


def test_turn_on_keeps_a_commented_line_and_removes_a_bare_one():
    new = yamltext.set_enabled(TEXT, "second", True)
    assert "  enabled: true          # keep this comment" in new
    off = yamltext.set_enabled(TEXT, "first", False)
    back = yamltext.set_enabled(off, "first", True)
    assert back == TEXT


def test_no_change_returns_same_text():
    assert yamltext.set_enabled(TEXT, "first", True) == TEXT
    assert yamltext.set_enabled(TEXT, "second", False) == TEXT


def test_flow_style_and_unknown_refused():
    text = "a: {event: stop, script: a.py}\n"
    with pytest.raises(CoreError) as e:
        yamltext.set_enabled(text, "a", False)
    assert e.value.code == "yaml_layout"
    with pytest.raises(CoreError) as e:
        yamltext.set_enabled(TEXT, "nope", False)
    assert e.value.code == "unknown_entry"


def test_crlf_kept():
    text = TEXT.replace("\n", "\r\n")
    new = yamltext.set_enabled(text, "first", False)
    assert "\r\n  enabled: false\r\n" in new and "\n" not in new.replace("\r\n", "")


def test_write_checked_rolls_back(tmp_path):
    f = tmp_path / "x.yaml"
    f.write_text("old\n")
    extra = tmp_path / "x.py"
    extra.write_text("print()")
    with pytest.raises(CoreError) as e:
        yamltext.write_checked(f, "new\n", lambda: ["broken"], extra=[extra])
    assert e.value.code == "yaml_edit"
    assert f.read_text() == "old\n" and not extra.exists()
    yamltext.write_checked(f, "new\n", lambda: [])
    assert f.read_text() == "new\n"
