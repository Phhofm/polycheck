

def test_semgrep_config_is_pinned_not_auto(monkeypatch, tmp_path):
    """--config=auto had a 9+ minute cold registry fetch (live,
    2026-12-02) — the pinned p/default ruleset is 4 s cold and keeps
    the seeded defect detected."""
    captured: dict = {}
    monkeypatch.setattr("polycheck.tools.semgrep.shutil.which",
                        lambda name: "/usr/bin/semgrep")
    monkeypatch.setattr("polycheck.tools.semgrep.subprocess.run",
                        lambda argv, **k: captured.update(argv=list(argv)) or
                        type("R", (), {"returncode": 0, "stdout": '{\"results\": []}', "stderr": ""})())
    semgrep = __import__("polycheck.tools.semgrep", fromlist=["SemgrepTool"]).SemgrepTool()
    semgrep.run(tmp_path)
    assert "--config" in captured["argv"]
    assert "auto" not in captured["argv"]
    assert "p/default" in captured["argv"]
