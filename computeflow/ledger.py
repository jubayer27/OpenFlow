"""Per-request conservative reservation and reconciliation."""

from dataclasses import dataclass
from threading import RLock

from computeflow.contracts import ComputeBudget, ModelDescriptor, Plan, Usage
from computeflow.planner import estimate_cost


@dataclass(frozen=True)
class LedgerSnapshot:
    reserved_tokens: int
    consumed_tokens: int | None
    reserved_micro_usd: int
    consumed_micro_usd: int | None
    model_calls: int
    usage_status: str
    verification_calls: int
    tool_calls: int
    violations: list[str]


class BudgetLedger:
    def __init__(self, budget: ComputeBudget):
        self.budget = budget
        self._lock = RLock()
        self._reserved: dict[str, Plan] = {}
        self._calls = 0
        self._reserved_tokens = 0
        self._reserved_cost = 0
        self._consumed_tokens: int | None = 0
        self._consumed_cost: int | None = 0
        self._usage_status = "known"
        self._seen: set[str] = set()
        self._verification_calls = 0
        self._violations: list[str] = []

    def reserve(self, action_id: str, plan: Plan) -> bool:
        with self._lock:
            if action_id in self._seen or self._calls >= self.budget.max_model_calls:
                return False
            if (
                self.budget.max_total_tokens is not None
                and self._reserved_tokens + plan.reserved_tokens > self.budget.max_total_tokens
            ):
                return False
            if (
                self.budget.max_cost_usd is not None
                and self._reserved_cost + plan.reserved_micro_usd
                > self.budget.max_cost_usd * 1_000_000
            ):
                return False
            self._reserved[action_id] = plan
            self._seen.add(action_id)
            self._calls += 1
            self._reserved_tokens += plan.reserved_tokens
            self._reserved_cost += plan.reserved_micro_usd
            return True

    def settle(self, action_id: str, usage: Usage | None, model: ModelDescriptor) -> None:
        with self._lock:
            plan = self._reserved.pop(action_id)
            if usage is None or not usage.known:
                self._usage_status = "unknown"
                self._consumed_tokens = None
                self._consumed_cost = None
                return  # Retain the entire reservation while provider billing is uncertain.
            actual_tokens = usage.total_tokens
            actual_cost = estimate_cost(model, usage.input_tokens, usage.output_tokens)
            if actual_tokens <= plan.reserved_tokens and actual_cost <= plan.reserved_micro_usd:
                self._reserved_tokens -= plan.reserved_tokens - actual_tokens
                self._reserved_cost -= plan.reserved_micro_usd - actual_cost
            else:
                self._usage_status = "actual_exceeded_reservation"
                self._reserved_tokens += actual_tokens - plan.reserved_tokens
                self._reserved_cost += actual_cost - plan.reserved_micro_usd
                self._violations.append(f"actual_usage_exceeded_reservation:{action_id}")
            if self._consumed_tokens is not None:
                self._consumed_tokens += actual_tokens
            if self._consumed_cost is not None:
                self._consumed_cost += actual_cost

    def reserve_verification(self) -> bool:
        """Local format check counts as verification, with no model tokens or API charge."""
        with self._lock:
            if self._verification_calls >= self.budget.max_verification_calls:
                return False
            self._verification_calls += 1
            return True

    def remaining_budget(self) -> ComputeBudget:
        with self._lock:
            budget = self.budget.model_copy(deep=True)
            budget.max_model_calls = max(0, budget.max_model_calls - self._calls)
            if budget.max_total_tokens is not None:
                budget.max_total_tokens = max(0, budget.max_total_tokens - self._reserved_tokens)
            if budget.max_cost_usd is not None:
                from decimal import Decimal

                budget.max_cost_usd = max(
                    Decimal(0), budget.max_cost_usd - Decimal(self._reserved_cost) / 1_000_000
                )
            return budget

    def snapshot(self) -> LedgerSnapshot:
        with self._lock:
            return LedgerSnapshot(
                self._reserved_tokens,
                self._consumed_tokens,
                self._reserved_cost,
                self._consumed_cost,
                self._calls,
                self._usage_status,
                self._verification_calls,
                0,
                list(self._violations),
            )
