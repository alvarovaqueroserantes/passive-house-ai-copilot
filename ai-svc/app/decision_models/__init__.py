"""the platform's own decision contract. `DOC 18 §5`, and the provider is not in it.

`ai-svc/app/decision_models/` is the package `DOC 18 §5` proposes, minus one file:
there is **no `jev_adapter.py`**. `DOC 18 §13` puts Jev at J1 and J0 is explicitly
*Jev todavía ausente*, so an empty adapter would be the half-feature this repository
has been bitten by three times. The SDK is not installed and a test says so.

    from app.decision_models import RuleDecisionModel, policy

J1 added `jev_adapter.py` and `shadow.py`, so the package is now the whole of
`DOC 18 §5`'s proposal. **`jev_adapter` is the only module in the repository allowed to
import `typesafe_sdk`** (`§5`), and a test asserts it.

The single caller is `cognition.turn_tasks._shadow_decisions`, which runs after a
durable turn is persisted and returns nothing to it. `PLATFORM_JEV_ENABLED` is false by
default, so on a deployment that has the package and the key the behaviour is still
exactly what it was until somebody turns it on.
"""
from .base import BaseDecisionModel, DecisionModel
from .bundles import (BundleTrial, COMPONENTS, MUTABILITY, may_optimise,
                      narrows_only, policy_bundle_now, trial_verdict)
from .calibration import CalibrationReport, NotCalibratable, Outcome, report
from .llm_adapter import LLMDecisionModel
from .policies import (CONTEXT_KEEP_CLASSES, MODEL_TIERS, POLICIES,
                       DecisionPolicy, UNREACHABLE, acting_policies, policy)
from .projection import (NEVER_DROP, UNTRUSTED_FEATURES, ContextCandidate,
                         ProjectionRefused, droppable, never_dropped, project,
                         projection_hash)
from .promotion import (PromotionVerdict, active_threshold,
                        evaluate_promotion, promote, rollback, unpromoted)
from .rules_adapter import RULES, RuleDecisionModel
from .shadow import Comparison, SliceReport, shadow_turn, slice_report
from .schemas import (BooleanQuestion, ChoiceQuestion, DecisionAnswer, DecisionBatch,
                      DecisionError, ScoreQuestion)

__all__ = [
    "BaseDecisionModel", "BooleanQuestion", "CalibrationReport", "ChoiceQuestion",
    "BundleTrial", "COMPONENTS", "MUTABILITY", "may_optimise", "narrows_only",
    "policy_bundle_now", "trial_verdict",
    "CONTEXT_KEEP_CLASSES", "ContextCandidate", "NEVER_DROP", "ProjectionRefused",
    "UNTRUSTED_FEATURES", "droppable", "never_dropped", "project",
    "projection_hash",
    "Comparison", "SliceReport", "shadow_turn", "slice_report",
    "DecisionAnswer", "DecisionBatch", "DecisionError", "DecisionModel",
    "DecisionPolicy", "LLMDecisionModel", "MODEL_TIERS", "NotCalibratable",
    "Outcome", "POLICIES", "PromotionVerdict", "active_threshold",
    "evaluate_promotion", "promote", "rollback", "unpromoted",
    "RULES", "RuleDecisionModel", "ScoreQuestion", "UNREACHABLE", "acting_policies",
    "policy", "report",
]
