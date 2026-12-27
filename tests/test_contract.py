from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from conftest import default_config, write_project
from doneproof import contract as contract_mod
from doneproof.config import load_config
from doneproof.contract import (
    collect_nodeids,
    contract_check,
    cover_criteria,
    evaluate_criteria,
    generate_contract_from_markdown,
    load_contract,
    matching_nodes,
    new_contract,
    validate_contract_data,
)
from doneproof.errors import ConfigError


def _contract(criteria):
    return {"schema": "doneproof/contract@1", "id": "t", "criteria": criteria}


def test_generate_contract_from_checkboxes_and_infers_kinds():
    md = """# Checkout tax

Intro paragraph that should not become a criterion when bullets exist.

## Acceptance
- [ ] When NY subtotal is $100 the tax must be $8.88.
- [x] Tax must never be negative (for all amounts) and must always be >= 0.
- [ ] Existing test test_legacy_tax must continue to pass.
- [ ] Show the receipt total.
"""
    c = generate_contract_from_markdown(md, "issue-482.md")
    assert c["schema"] == "doneproof/contract@1"
    assert c["id"] == "draft-issue-482"
    assert [x["id"] for x in c["criteria"]] == ["C1", "C2", "C3", "C4"]
    assert [x["kind"] for x in c["criteria"]] == ["example", "forbidden", "regression", "example"]
    assert all(x["test_ref"] == "" for x in c["criteria"])
    validate_contract_data(c)


def test_generate_contract_from_bullets_and_paragraph_fallback_and_chinese():
    bullets = generate_contract_from_markdown("## 需求\n1. 收货地 NY，商品 $100 → 税 $8.88\n2) 不得对免税州收税\n", "x.md")
    assert len(bullets["criteria"]) == 2
    assert bullets["criteria"][1]["kind"] == "forbidden"
    para = generate_contract_from_markdown("# Title\n\nAll prices must always be rounded to cents. Show the total on receipts.", "y.md")
    assert len(para["criteria"]) == 2
    with pytest.raises(ConfigError):
        generate_contract_from_markdown("", "z.md")
    with pytest.raises(ConfigError):
        generate_contract_from_markdown("```\n- [ ] hidden in fence\n```\n", "z.md")


def test_new_contract_offline_and_llm_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    issue = tmp_path / "issue.md"
    issue.write_text("- [ ] add tax\n", encoding="utf-8")
    out = tmp_path / "out.yaml"
    c, warning, used = new_contract(tmp_path, issue, out, no_llm=True)
    assert used is False and warning is None
    assert yaml.safe_load(out.read_text(encoding="utf-8"))["id"] == c["id"]

    monkeypatch.setenv("DONEPROOF_LLM_API_KEY", "fake")
    draft = _contract([{"id": "C1", "kind": "example", "statement": "llm statement", "test_ref": ""}])
    monkeypatch.setattr(contract_mod, "_llm_generate", lambda markdown, source: draft)
    c2, warning2, used2 = new_contract(tmp_path, issue, out, no_llm=False)
    assert used2 is True and warning2 is None and c2["criteria"][0]["statement"] == "llm statement"

    monkeypatch.setattr(contract_mod, "_llm_generate", lambda markdown, source: (_ for _ in ()).throw(RuntimeError("offline")))
    c3, warning3, used3 = new_contract(tmp_path, issue, out, no_llm=False)
    assert used3 is False and "offline" in (warning3 or "") and c3["criteria"][0]["statement"] == "add tax"

    c4, warning4, used4 = new_contract(tmp_path, issue, out, no_llm=False, offline=True)
    assert used4 is False and warning4 is None
    with pytest.raises(ConfigError):
        new_contract(tmp_path, tmp_path / "missing.md", out, no_llm=True)


def test_validate_contract_rejects_bad_shapes():
    with pytest.raises(ConfigError):
        validate_contract_data([])
    with pytest.raises(ConfigError):
        validate_contract_data({"schema": "bad", "id": "x", "criteria": []})
    with pytest.raises(ConfigError):
        validate_contract_data({"schema": "doneproof/contract@1", "id": "", "criteria": []})
    with pytest.raises(ConfigError):
        validate_contract_data(_contract([]))
    with pytest.raises(ConfigError):
        validate_contract_data(_contract(["x"]))
    with pytest.raises(ConfigError):
        validate_contract_data(_contract([{"id": "", "statement": "s"}]))
    with pytest.raises(ConfigError):
        validate_contract_data(_contract([{"id": "C1", "kind": "example", "statement": "a"}, {"id": "C1", "kind": "example", "statement": "b"}]))
    with pytest.raises(ConfigError):
        validate_contract_data(_contract([{"id": "C1", "kind": "nope", "statement": "b"}]))
    with pytest.raises(ConfigError):
        validate_contract_data(_contract([{"id": "C1", "kind": "example", "statement": ""}]))
    with pytest.raises(ConfigError):
        validate_contract_data(_contract([{"id": "C1", "kind": "example", "statement": "x", "test_ref": 5}]))
    c = validate_contract_data({"schema": "doneproof/contract@1", "id": "x", "source": "s", "criteria": [{"id": "C1", "statement": "s"}]})
    assert c["criteria"][0]["kind"] == "example" and c["criteria"][0]["test_ref"] == ""


def test_cover_and_evaluate_criteria_variants():
    c = _contract([
        {"id": "C1", "kind": "example", "statement": "a", "test_ref": "tests/test_a.py::test_one"},
        {"id": "C2", "kind": "property", "statement": "b", "test_ref": "tests/test_a.py::test_param"},
        {"id": "C3", "kind": "example", "statement": "c", "test_ref": ""},
        {"id": "C4", "kind": "example", "statement": "d", "test_ref": "tests/test_a.py::test_missing"},
    ])
    nodes = ["tests/test_a.py::test_one", "tests/test_a.py::test_param[a]", "tests/test_a.py::test_param[b]", "tests/test_a.py::test_other"]
    assert matching_nodes("tests/test_a.py::test_param", nodes) == nodes[1:3]
    assert matching_nodes("", nodes) == []
    covered = cover_criteria(c, nodes)
    assert [x["status"] for x in covered] == ["COVERED", "COVERED", "UNCOVERED", "UNCOVERED"]
    assert covered[0]["reason"] == "test_ref collected"
    results = {
        nodes[0]: {"outcome": "passed"},
        nodes[1]: {"outcome": "passed"},
        nodes[2]: {"outcome": "failed"},
        nodes[3]: {"outcome": "passed"},
    }
    ev = evaluate_criteria(c, results)
    assert [x["status"] for x in ev] == ["PASSED", "FAILED", "UNCOVERED", "UNCOVERED"]
    assert "test_param[b]" in ev[1]["reason"]


def test_contract_check_collects_real_pytest_nodes(tmp_path: Path):
    root = write_project(tmp_path, {
        "logic.py": "def add(a, b):\n    return a + b\n",
        "tests/test_logic.py": "from logic import add\n\ndef test_add():\n    assert add(1, 2) == 3\n\ndef test_other():\n    assert True\n",
        "doneproof.contract.yaml": yaml.safe_dump(_contract([
            {"id": "C1", "kind": "example", "statement": "adds", "test_ref": "tests/test_logic.py::test_add"},
            {"id": "C2", "kind": "example", "statement": "missing", "test_ref": ""},
        ])),
    })
    cfg = load_config(root)
    assert set(collect_nodeids(root, cfg)) == {"tests/test_logic.py::test_add", "tests/test_logic.py::test_other"}
    result = contract_check(root, cfg)
    assert result["ok"] is False and result["uncovered"] == ["C2"]
    assert result["criteria"][0]["status"] == "COVERED"
    c, h = load_contract(root, cfg)
    assert c["id"] == "t" and h.startswith("sha256:")


def test_contract_check_passes_and_errors(tmp_path: Path):
    root = write_project(tmp_path, {
        "tests/test_logic.py": "def test_add():\n    assert 1 + 1 == 2\n",
        "doneproof.contract.yaml": yaml.safe_dump(_contract([{"id": "C1", "kind": "example", "statement": "x", "test_ref": "tests/test_logic.py::test_add"}])),
    })
    cfg = load_config(root)
    assert contract_check(root, cfg)["ok"] is True

    empty = write_project(tmp_path / "empty", {"tests/test_none.py": "# no tests\n"})
    (empty / "doneproof.contract.yaml").write_text(yaml.safe_dump(_contract([{"id": "C1", "kind": "example", "statement": "x", "test_ref": "tests/test_none.py::test_x"}])), encoding="utf-8")
    assert contract_check(empty, load_config(empty))["ok"] is False
    with pytest.raises(ConfigError):
        contract_check(write_project(tmp_path / "nocontract", {"tests/test_x.py": "def test_x():\n    assert True\n"}), load_config(tmp_path / "nocontract"))
    bad = write_project(tmp_path / "bad", {"doneproof.contract.yaml": "schema: [unclosed\n"})
    with pytest.raises(ConfigError):
        load_contract(bad, load_config(bad))
