"""The --self-test flag the installer build runs on the packaged app."""

from phonebridge import selftest
from phonebridge.app import parse_args


def test_self_test_flag_parses():
    assert parse_args(["x", "--self-test"]).self_test == ""
    assert parse_args(["x", "--self-test", "out.txt"]).self_test == "out.txt"
    assert parse_args(["x"]).self_test is None


def test_self_test_reports_each_check(tmp_path, monkeypatch):
    monkeypatch.setattr(selftest, "CHECKS", [("Good", lambda: "fine"),
                                             ("Bad", lambda: (_ for _ in ()).throw(OSError("no dll")))])
    out = tmp_path / "report.txt"
    assert selftest.run(str(out)) == 1
    text = out.read_text()
    assert "PASS  Good: fine" in text and "FAIL  Bad: OSError: no dll" in text
    assert text.rstrip().endswith("RESULT: FAIL")


def test_real_self_test_passes(tmp_path):
    out = tmp_path / "report.txt"
    code = selftest.run(str(out))
    assert code == 0, out.read_text()
