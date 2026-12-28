"""Coerência de um veredito com o dossiê e com o gate `gate.fimathe.v2` (brief §6.9).

O servidor **não recalcula nem altera** o gate do Trader: só confere que o que ele mandou é coerente.
Tudo aqui é puro (entrada = veredito já validado + payload do dossiê + config do gate).

Regras (cada violação vira `422 gate_inconsistent` com o nome da regra na mensagem):
- `gate_version`: `gate.version` diferente da versão em `config/gate.yaml`;
- `side_mismatch`: lado do veredito ≠ `fimathe.side_resolved` do dossiê (quando o dossiê resolveu o lado);
- `unknown_condition`: `failed_conditions` com nome fora da lista do gate;
- `passed_with_failed_conditions`: `passed=true` com `failed_conditions` não vazio;
- `<condição>`: `passed=true` mas a condição não vale (ex.: `action_enter_p`, `news_risk_max`, `late_no`,
  `state_triggered_same_side`, `stop_suggestion_present`);
- `failed_without_conditions`: `passed=false` sem nenhuma condição listada;
- `failed_condition_holds`: `passed=false` listando uma condição que na verdade vale;
- `enter_without_trigger` / `enter_on_invalidated`: `action=enter` com `fimathe.state` ≠ `*_triggered` do
  mesmo lado, ou com `state_detail.invalidated=true`;
- `late_requires_wait_or_pass`: `late=yes` com `action=enter`;
- `no_trigger_requires_pass`: estado sem gatilho ou invalidado com ação ≠ `pass`.

Contradições com fatos do motor (aceitas só com `override=true` + `notes` não vazio; ficam registradas):
- `closed_beyond_zn_vs_engine_trigger`: `closed_beyond_zn=yes` mas `fimathe.trigger.occurred=false`;
- `late_vs_engine_late_flag`: `late=no` mas `fimathe.consumed.late_flag=true`.

Não existe condição de R:R mínimo (confirmado pelo usuário em 10/12/2026).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, model_validator

from xau.calc.types import MISSING
from xau.configfiles import load_yaml


def _reject_bool(v: Any) -> Any:
    if isinstance(v, bool):
        raise ValueError("boolean is not a valid number")
    return v


YesNo = Literal["yes", "no"]
Probability = Annotated[float, BeforeValidator(_reject_bool), Field(ge=0.0, le=1.0, allow_inf_nan=False)]
NewsRiskScore = Annotated[int, BeforeValidator(_reject_bool), Field(ge=1, le=5)]


class YesNoAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    answer: YesNo
    p: Probability


class NewsRiskAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    score: NewsRiskScore
    p: Probability


class ActionAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    answer: Literal["enter", "wait_retest", "pass"]
    p: Probability


class Answers(BaseModel):
    model_config = ConfigDict(extra="forbid")
    cr_valid: YesNoAnswer
    closed_beyond_zn: YesNoAnswer | None = None
    closed_outside: YesNoAnswer | None = None  # alias antigo (só no modo de gatilho antigo)
    with_50_context: YesNoAnswer
    late: YesNoAnswer
    news_risk: NewsRiskAnswer
    action: ActionAnswer

    @model_validator(mode="after")
    def _one_trigger_key(self) -> Answers:
        if (self.closed_beyond_zn is None) == (self.closed_outside is None):
            raise ValueError("exactly one of closed_beyond_zn / closed_outside is required")
        return self

    @property
    def trigger_answer(self) -> YesNoAnswer:
        ans = self.closed_beyond_zn or self.closed_outside
        assert ans is not None
        return ans

    def normalized(self) -> dict[str, Any]:
        """Respostas com a chave atual (`closed_beyond_zn`), sem o alias."""
        data = self.model_dump(exclude={"closed_outside", "closed_beyond_zn"})
        data["closed_beyond_zn"] = self.trigger_answer.model_dump()
        return data


class GateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: str = Field(min_length=1, max_length=32)
    passed: bool
    failed_conditions: list[str] = Field(default_factory=list, max_length=32)
    applied_by: str = Field(default="trader", min_length=1, max_length=64)


@dataclass(frozen=True, slots=True)
class GateConfig:
    version: str
    action_enter_min_p: float
    news_risk_max: int
    conditions: tuple[str, ...]
    overridable_rules: tuple[str, ...]
    legacy_entry_trigger_modes: tuple[str, ...]


def load_gate_config(path: str | Path) -> GateConfig:
    raw = load_yaml(path)
    th = raw.get("thresholds", {})
    if str(th.get("min_rr", "none")).lower() not in {"none", "null", ""}:
        # proteção: o dono removeu o R:R mínimo por escrito; o motor se recusa a aplicá-lo
        raise ValueError("gate.yaml: min_rr is not supported (no minimum R:R in the gate)")
    return GateConfig(
        version=str(raw["version"]),
        action_enter_min_p=float(th["action_enter_min_p"]),
        news_risk_max=int(th["news_risk_max"]),
        conditions=tuple(str(c) for c in raw["conditions"]),
        overridable_rules=tuple(str(c) for c in raw.get("overridable_rules", [])),
        legacy_entry_trigger_modes=tuple(str(c) for c in raw.get("legacy_entry_trigger_modes", [])),
    )


class CoherenceError(Exception):
    def __init__(self, code: str, rule: str, message: str) -> None:
        super().__init__(f"rule={rule}: {message}")
        self.code = code
        self.rule = rule


def dig(payload: Mapping[str, Any], path: str) -> Any:
    """Valor em `a.b.c` ou `MISSING` se algum nível faltar."""
    cur: Any = payload
    for part in path.split("."):
        if not isinstance(cur, Mapping) or part not in cur:
            return MISSING
        cur = cur[part]
    return cur


@dataclass(frozen=True, slots=True)
class DossierFacts:
    side_resolved: str
    state: str
    invalidated: bool
    trigger_occurred: Any  # True | False | "missing"
    late_flag: Any  # True | False | "missing"
    stop_present: bool
    entry_trigger_mode: str

    @classmethod
    def from_payload(cls, payload: Mapping[str, Any]) -> DossierFacts:
        stop = dig(payload, "fimathe.stop_suggestion")
        price = stop.get("price") if isinstance(stop, Mapping) else None
        return cls(
            side_resolved=str(dig(payload, "fimathe.side_resolved")),
            state=str(dig(payload, "fimathe.state")),
            invalidated=dig(payload, "fimathe.state_detail.invalidated") is True,
            trigger_occurred=dig(payload, "fimathe.trigger.occurred"),
            late_flag=dig(payload, "fimathe.consumed.late_flag"),
            stop_present=isinstance(price, int | float) and not isinstance(price, bool),
            entry_trigger_mode=str(dig(payload, "fimathe.entry_trigger_mode")),
        )


def evaluate_conditions(answers: Answers, side: str, facts: DossierFacts, cfg: GateConfig) -> dict[str, bool]:
    """Valor de cada condição do gate (sem R:R)."""
    return {
        "action_enter_p": answers.action.answer == "enter" and answers.action.p >= cfg.action_enter_min_p,
        "cr_valid": answers.cr_valid.answer == "yes",
        "closed_beyond_zn": answers.trigger_answer.answer == "yes",
        "with_50_context": answers.with_50_context.answer == "yes",
        "late_no": answers.late.answer == "no",
        "news_risk_max": answers.news_risk.score <= cfg.news_risk_max,
        "state_triggered_same_side": facts.state == f"{side}_triggered" and not facts.invalidated,
        "stop_suggestion_present": facts.stop_present,
    }


def _fail(rule: str, message: str, code: str = "gate_inconsistent") -> CoherenceError:
    return CoherenceError(code, rule, message)


def check_coherence(
    *,
    answers: Answers,
    gate: GateIn,
    side: str,
    override: bool,
    notes: str,
    payload: Mapping[str, Any],
    cfg: GateConfig,
) -> list[str]:
    """Levanta `CoherenceError` na primeira incoerência. Devolve as regras aceitas por override."""
    facts = DossierFacts.from_payload(payload)

    if gate.version != cfg.version:
        raise _fail("gate_version", f"gate.version must be {cfg.version!r}")
    if answers.closed_outside is not None and facts.entry_trigger_mode not in cfg.legacy_entry_trigger_modes:
        raise _fail(
            "closed_outside_alias",
            f"closed_outside is only accepted for legacy entry_trigger_mode; dossier uses "
            f"{facts.entry_trigger_mode!r} (use closed_beyond_zn)",
            code="question_key_mismatch",
        )
    if facts.side_resolved in {"buy", "sell"} and side != facts.side_resolved:
        raise _fail(
            "side_mismatch", f"verdict side {side!r} != dossier side_resolved {facts.side_resolved!r}"
        )

    conds = evaluate_conditions(answers, side, facts, cfg)
    unknown = sorted(set(gate.failed_conditions) - set(cfg.conditions))
    if unknown:
        raise _fail(
            "unknown_condition",
            f"failed_conditions has unknown names {unknown}; valid: {list(cfg.conditions)}",
        )
    if gate.passed:
        if gate.failed_conditions:
            raise _fail("passed_with_failed_conditions", "gate.passed=true requires failed_conditions=[]")
        for name in cfg.conditions:
            if not conds.get(name, False):
                raise _fail(name, f"gate.passed=true but condition {name!r} does not hold")
    else:
        if not gate.failed_conditions:
            raise _fail(
                "failed_without_conditions", "gate.passed=false requires at least one failed condition"
            )
        holding = [c for c in gate.failed_conditions if conds.get(c, False)]
        if holding:
            raise _fail("failed_condition_holds", f"listed as failed but holds: {holding}")

    action = answers.action.answer
    if action == "enter":
        if facts.invalidated:
            raise _fail("enter_on_invalidated", "action=enter but fimathe.state_detail.invalidated=true")
        if facts.state != f"{side}_triggered":
            raise _fail(
                "enter_without_trigger",
                f"action=enter requires fimathe.state={side}_triggered (got {facts.state!r})",
            )
        if answers.late.answer == "yes":
            raise _fail("late_requires_wait_or_pass", "late=yes allows only wait_retest or pass")
    if (
        facts.state in {"buy_armed", "sell_armed", "waiting", "no_cr", "invalidated"} or facts.invalidated
    ) and action != "pass":
        raise _fail(
            "no_trigger_requires_pass", f"fimathe.state={facts.state!r} (no trigger yet) requires action=pass"
        )

    contradictions: list[str] = []
    if answers.trigger_answer.answer == "yes" and facts.trigger_occurred is False:
        contradictions.append("closed_beyond_zn_vs_engine_trigger")
    if answers.late.answer == "no" and facts.late_flag is True:
        contradictions.append("late_vs_engine_late_flag")
    if contradictions:
        not_overridable = [c for c in contradictions if c not in cfg.overridable_rules]
        if not_overridable:
            raise _fail(not_overridable[0], "contradicts an engine fact and is not overridable")
        if not (override and notes.strip()):
            raise _fail(
                contradictions[0],
                f"answers contradict engine facts {contradictions}; "
                "requires override=true and non-empty notes",
            )
    return contradictions
