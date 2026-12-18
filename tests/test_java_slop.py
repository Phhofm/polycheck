"""java-slop adapter tests — batch D of the scb-check port; every rule
live-probed against a seeded defect (batch discipline)."""

from __future__ import annotations

from pathlib import Path

import yaml

from polycheck.tools.java_slop import JavaSlopTool


def test_rules_file_covers_batch_d():
    docs = list(yaml.safe_load_all(
        JavaSlopTool()._rules_path().read_text(encoding="utf-8")))
    ids = {d["id"] for d in docs}
    assert {
        "java-debug-print", "java-boolean-return-ladder",
        "java-else-after-return",
    } <= ids
    assert all(d["language"] == "java" for d in docs)


def test_is_applicable_needs_java_source(tmp_path: Path):
    assert JavaSlopTool().is_applicable(tmp_path) is False
    (tmp_path / "A.java").write_text("class A {}\n", encoding="utf-8")
    assert JavaSlopTool().is_applicable(tmp_path) is True


def test_batch_d_rules_fire_on_live_fixture(tmp_path: Path):
    (tmp_path / "A.java").write_text(
        "public class A {\n"
        "    void debug(String s) {\n"
        "        System.out.println(\"debug: \" + s);\n"
        "        if (s.isEmpty()) {\n"
        "            return;\n"
        "        } else {\n"
        "            log(s);\n"
        "        }\n"
        "    }\n"
        "    boolean isEven(int n) {\n"
        "        if (n % 2 == 0) {\n"
        "            return true;\n"
        "        } else {\n"
        "            return false;\n"
        "        }\n"
        "    }\n"
        "}\n",
        encoding="utf-8",
    )
    findings = JavaSlopTool().run(tmp_path)
    rules = {f.rule: f for f in findings}
    assert set(rules) == {
        "java-debug-print", "java-else-after-return",
        "java-boolean-return-ladder",
    }
    # the boolean ladder must NOT double-flag as else-after-return
    assert rules["java-else-after-return"].line == 4
