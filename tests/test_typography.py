from types import SimpleNamespace

from anzhuo.config import Config
from anzhuo.engines.base import typography_rules


def test_personal_typography(tmp_path):
    path = tmp_path / "type.md"
    r = SimpleNamespace(cfg=Config())
    s = SimpleNamespace(owner="admin", root="", engine="codex")
    assert not typography_rules(r, s)
    r.cfg.typography_file = str(path)
    assert not typography_rules(r, s)
    path.write_text("标题按语义分行", encoding="utf-8")
    assert "标题按语义分行" in typography_rules(r, s)
    s.engine = "claude"
    assert not typography_rules(r, s)
    s.engine = "gemini"
    assert "标题按语义分行" in typography_rules(r, s)
    s.owner = "user"
    assert not typography_rules(r, s)
    s.owner, s.root = "admin", str(tmp_path)
    assert not typography_rules(r, s)
