from __future__ import annotations

import pytest

from telescope_cli.config import parse_config
from telescope_cli.steps import (base, calc, choose, estimate, extract, interpret, match, pick_cells, plan, propose,
                                 read_attrs, relate, resolve, synthesize)
from telescope_cli.steps.bundle import budget

FIELDS = {
    plan: ["children", "kind", "question", "target"],
    choose: ["option", "queries", "text", "kind", "refs", "reason"],
    extract: ["picks", "units", "number", "speaker", "nature", "subject", "item", "none"],
    estimate: ["based_on", "premises", "value", "low", "high", "label", "like", "target_time", "falsifier",
               "counter", "scenario", "text"],
    propose: ["based_on", "counter", "unverified", "text"],
    synthesize: ["sentences", "text", "claims", "tag"],
    pick_cells: ["cells", "row", "col", "speaker", "nature", "subject"],
    read_attrs: ["unit", "basis", "period", "value", "at"],
    calc: ["expr", "inputs", "test", "op", "threshold"],
    match: ["pick", "rejected", "cand", "reason"],
    resolve: ["pick", "type"],
    relate: ["type", "type_label", "src", "dst", "attrs", "name", "claim"],
    interpret: ["op", "target", "text", "value"],
}


@pytest.mark.parametrize("mod", list(FIELDS), ids=lambda m: m.__name__.rsplit(".", 1)[-1])
def test_prompt_exists_fields_and_budget(mod) -> None:
    path = base.PROMPTS_ROOT / "default" / f"{mod.SPEC.type}.md"
    text = path.read_text(encoding="utf-8")
    for f in FIELDS[mod]:
        assert f in text, (path.name, f)
    cfg = parse_config({"models": {"local-a": {"adapter": "openai", "base_url": "http://localhost:8000/v1",
                                               "model": "m", "max_input_tokens": 8000, "chars_per_token": 2.0}}})
    budget(cfg.model("local-a"), base._system(text, mod.SPEC, None))     # 25%를 넘으면 ConfigError
