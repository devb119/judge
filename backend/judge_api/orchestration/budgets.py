"""Workflow-wide budget ledger with atomic capacity reservations."""

import asyncio
from dataclasses import dataclass
from time import monotonic

from judge_api.orchestration.schemas import (
    BudgetState,
    Pricing,
    UsageBasis,
    WorkflowBudgets,
)


@dataclass
class Reservation:
    slots: int
    input_tokens: int
    output_tokens: int
    tool_calls: int
    settled: int = 0


class BudgetDenied(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class BudgetLedger:
    """Tracks reserved and consumed capacity across concurrent agent runs.

    Capacity is reserved before tasks launch, so parallel runs cannot exceed a
    global limit. Missing provider usage is never counted as zero: the local
    estimate is used for enforcement and the execution is reported as estimated
    or unknown.
    """

    def __init__(
        self, budgets: WorkflowBudgets, provider: str, pricing: Pricing | None
    ) -> None:
        self.budgets = budgets
        self.provider = provider
        self.pricing = pricing
        self.started = monotonic()
        self.lock = asyncio.Lock()
        self.state = BudgetState(
            max_agent_executions=budgets.max_agent_executions,
            max_tool_calls=budgets.max_tool_calls,
            max_input_tokens=budgets.max_input_tokens,
            max_output_tokens=budgets.max_output_tokens,
            max_wall_seconds=budgets.max_wall_seconds,
            cost_basis="offline-no-charge" if provider == "mock" else "unknown",
            estimated_cost_usd=0.0 if provider == "mock" else None,
        )
        self.reserved_tokens_in = 0
        self.reserved_tokens_out = 0
        self.reserved_tools = 0
        self.unpriced = False

    def remaining_seconds(self) -> float:
        return self.budgets.max_wall_seconds - (monotonic() - self.started)

    def consumed_input(self) -> int:
        return self.state.reported_input_tokens + self.state.estimated_input_tokens

    def consumed_output(self) -> int:
        return self.state.reported_output_tokens + self.state.estimated_output_tokens

    def available_slots(self, keep: int = 0) -> int:
        state = self.state
        return max(
            0,
            state.max_agent_executions
            - state.agent_executions
            - state.reserved_executions
            - keep,
        )

    async def reserve(
        self,
        slots: int,
        *,
        input_tokens: int,
        output_tokens: int,
        tool_calls: int,
        keep: int = 0,
    ) -> Reservation:
        async with self.lock:
            state = self.state
            if self.remaining_seconds() <= 0:
                raise BudgetDenied("time_budget")
            if slots > self.available_slots(keep):
                raise BudgetDenied("max_agent_executions")
            if (
                self.consumed_input() + self.reserved_tokens_in + input_tokens
                > state.max_input_tokens
                or self.consumed_output() + self.reserved_tokens_out + output_tokens
                > state.max_output_tokens
            ):
                raise BudgetDenied("token_budget")
            if (
                state.tool_calls + self.reserved_tools + tool_calls
                > state.max_tool_calls
            ):
                raise BudgetDenied("tool_budget")
            limit = self.budgets.max_estimated_cost_usd
            if limit is not None:
                if state.estimated_cost_usd is None:
                    raise BudgetDenied("cost_budget")
                if (
                    state.estimated_cost_usd + self.price(input_tokens, output_tokens)
                    > limit
                ):
                    raise BudgetDenied("cost_budget")
            state.reserved_executions += slots
            self.reserved_tokens_in += input_tokens
            self.reserved_tokens_out += output_tokens
            self.reserved_tools += tool_calls
            return Reservation(slots, input_tokens, output_tokens, tool_calls)

    def price(self, input_tokens: int, output_tokens: int) -> float:
        if self.provider == "mock":
            return 0.0
        if self.pricing is None:
            # Unknown cost is never zero. Callers only price when a cost is
            # being tracked, which needs a pricing table for remote providers.
            raise ValueError("No pricing table: the cost is unknown.")
        return (
            input_tokens * self.pricing.input_usd_per_million
            + output_tokens * self.pricing.output_usd_per_million
        ) / 1_000_000

    async def release(self, reservation: Reservation, slots: int | None = None) -> None:
        """Return unused capacity for slots that never launched."""
        async with self.lock:
            count = reservation.slots - reservation.settled if slots is None else slots
            if count <= 0:
                return
            share = count / reservation.slots
            self.state.reserved_executions -= count
            self.reserved_tokens_in -= round(reservation.input_tokens * share)
            self.reserved_tokens_out -= round(reservation.output_tokens * share)
            self.reserved_tools -= round(reservation.tool_calls * share)
            reservation.settled += count

    async def settle(self, reservation: Reservation, result) -> UsageBasis:
        """Convert one reserved slot into consumed usage from a RunResult."""
        async with self.lock:
            state = self.state
            share = 1 / reservation.slots
            state.reserved_executions -= 1
            self.reserved_tokens_in -= round(reservation.input_tokens * share)
            self.reserved_tokens_out -= round(reservation.output_tokens * share)
            self.reserved_tools -= round(reservation.tool_calls * share)
            reservation.settled += 1
            state.agent_executions += 1
            if result is None:
                state.unknown_usage_executions += 1
                return "unknown"
            state.tool_calls += len(result.tools)
            embedding = result.embedding_usage
            state.embedding_requests += embedding.requests
            if embedding.requests:
                if embedding.input_tokens is None:
                    state.embedding_unknown_requests += embedding.requests
                else:
                    state.embedding_input_tokens += embedding.input_tokens
            usage, estimate = result.usage, result.estimated_usage
            state.generative_requests += usage.requests
            if result.provider == "deterministic":
                return "none"
            if usage.input_tokens is not None and usage.output_tokens is not None:
                state.reported_input_tokens += usage.input_tokens
                state.reported_output_tokens += usage.output_tokens
                if state.estimated_cost_usd is not None and self.provider != "mock":
                    state.estimated_cost_usd += self.price(
                        usage.input_tokens, usage.output_tokens
                    )
                return "reported"
            state.estimated_input_tokens += estimate.input_tokens or 0
            state.estimated_output_tokens += estimate.output_tokens or 0
            if result.provider == "mock":
                return "estimated"
            # A remote request without reported usage leaves cost unknown.
            state.unknown_usage_executions += 1
            state.estimated_cost_usd = None
            state.cost_basis = "unknown"
            return "unknown"

    def snapshot(self) -> BudgetState:
        state = self.state.model_copy(deep=True)
        state.elapsed_seconds = round(monotonic() - self.started, 3)
        if self.provider != "mock":
            if self.pricing is None or state.unknown_usage_executions:
                state.estimated_cost_usd = None
                state.cost_basis = "unknown"
            else:
                state.cost_basis = "estimated-from-pricing"
        exhausted = []
        if state.agent_executions >= state.max_agent_executions:
            exhausted.append("max_agent_executions")
        if self.consumed_input() >= state.max_input_tokens:
            exhausted.append("input_tokens")
        if self.consumed_output() >= state.max_output_tokens:
            exhausted.append("output_tokens")
        if state.tool_calls >= state.max_tool_calls:
            exhausted.append("tool_calls")
        if self.remaining_seconds() <= 0:
            exhausted.append("time")
        state.exhausted = exhausted
        return state
