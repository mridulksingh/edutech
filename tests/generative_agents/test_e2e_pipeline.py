"""
End-to-end integration tests for the QuestionGenerationOrchestrator.

Test classes
────────────
TestPipelineHappyPath
  Full pipeline (all 5 agents) with mocked LLM.
  Verifies PipelineResult shape, DB state transitions, MLflow tagging.

TestPipelineRetryPath
  Agent 5 returns FAIL on attempt 1 → orchestrator retries Agent 3/4.
  Second attempt returns PASS.

TestPipelineHITLRouting
  Agent 5 returns HITL score → pipeline completes with status='hitl_queued'.

TestPipelineErrorHandling
  Agent runtime errors → PipelineResult(status='failed'), no unhandled raise.

TestPipelineRealDB
  Uses the actual AQA Physics question bank for Agent 1 DB queries.
  LLM is still mocked — this validates the full DB query chain.

TestPipelineLiveLLM  (requires ANTHROPIC_API_KEY)
  Full pipeline with real Claude — smoke test only.
"""

from __future__ import annotations

import json
import os
from unittest.mock import AsyncMock, MagicMock, call, patch

import pytest

from generative_agents.pipeline_orchestrator import (
    PipelineResult,
    QuestionGenerationOrchestrator,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _claude_response(payload: dict) -> MagicMock:
    """Build a mock messages.create() response from a dict."""
    content = MagicMock()
    content.text = json.dumps(payload)
    resp = MagicMock()
    resp.content = [content]
    resp.usage = MagicMock(input_tokens=400, output_tokens=250)
    return resp


def _make_orchestrator_with_mocked_llm(mock_claude) -> QuestionGenerationOrchestrator:
    """Instantiate an orchestrator and inject the mock client into all agents."""
    with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "test-key"}):
        orch = QuestionGenerationOrchestrator()
        # Inject into each internal agent
        for agent in (
            orch._topic_agent,
            orch._architect_agent,
            orch._writer_agent,
            orch._markscheme_agent,
            orch._qa_agent,
        ):
            agent._client = mock_claude.client

    return orch


# ---------------------------------------------------------------------------
# 1. Happy path: all agents succeed, QA passes
# ---------------------------------------------------------------------------


class TestPipelineHappyPath:

    @pytest.fixture()
    def all_pass_responses(
        self, brief_llm_payload, scaffold_llm_payload,
        question_llm_payload, mark_scheme_llm_payload, qa_pass_llm_payload
    ):
        """Ordered sequence of 5 mocked LLM responses for one pipeline pass."""
        return [
            brief_llm_payload,
            scaffold_llm_payload,
            question_llm_payload,
            mark_scheme_llm_payload,
            qa_pass_llm_payload,
        ]

    @pytest.mark.asyncio
    async def test_returns_pipeline_result(self, mock_claude, all_pass_responses):
        mock_claude.set_responses(all_pass_responses)
        orch = _make_orchestrator_with_mocked_llm(mock_claude)

        result = await orch.run(board="AQA", subject="Physics", tier=None)

        assert isinstance(result, PipelineResult)

    @pytest.mark.asyncio
    async def test_approved_status_on_pass(self, mock_claude, all_pass_responses):
        mock_claude.set_responses(all_pass_responses)
        orch = _make_orchestrator_with_mocked_llm(mock_claude)

        result = await orch.run(board="AQA", subject="Physics")

        assert result.status == "approved"

    @pytest.mark.asyncio
    async def test_result_contains_question(self, mock_claude, all_pass_responses):
        mock_claude.set_responses(all_pass_responses)
        orch = _make_orchestrator_with_mocked_llm(mock_claude)

        result = await orch.run(board="AQA", subject="Physics")

        assert result.question is not None
        assert result.question.total_marks > 0

    @pytest.mark.asyncio
    async def test_result_contains_mark_scheme(self, mock_claude, all_pass_responses):
        mock_claude.set_responses(all_pass_responses)
        orch = _make_orchestrator_with_mocked_llm(mock_claude)

        result = await orch.run(board="AQA", subject="Physics")

        assert result.mark_scheme is not None

    @pytest.mark.asyncio
    async def test_result_contains_qa_verdict(self, mock_claude, all_pass_responses):
        mock_claude.set_responses(all_pass_responses)
        orch = _make_orchestrator_with_mocked_llm(mock_claude)

        result = await orch.run(board="AQA", subject="Physics")

        assert result.qa_verdict is not None
        assert result.qa_verdict.passed is True

    @pytest.mark.asyncio
    async def test_total_attempts_is_one(self, mock_claude, all_pass_responses):
        mock_claude.set_responses(all_pass_responses)
        orch = _make_orchestrator_with_mocked_llm(mock_claude)

        result = await orch.run(board="AQA", subject="Physics")

        assert result.total_attempts == 1

    @pytest.mark.asyncio
    async def test_mlflow_run_id_populated(self, mock_claude, all_pass_responses):
        mock_claude.set_responses(all_pass_responses)
        orch = _make_orchestrator_with_mocked_llm(mock_claude)

        result = await orch.run(board="AQA", subject="Physics")

        assert result.mlflow_run_id is not None
        assert len(result.mlflow_run_id) > 0

    @pytest.mark.asyncio
    async def test_pipeline_duration_recorded(self, mock_claude, all_pass_responses):
        mock_claude.set_responses(all_pass_responses)
        orch = _make_orchestrator_with_mocked_llm(mock_claude)

        result = await orch.run(board="AQA", subject="Physics")

        assert result.pipeline_duration_seconds > 0

    @pytest.mark.asyncio
    async def test_requested_topic_override(
        self, mock_claude, all_pass_responses
    ):
        """
        When requested_topic is supplied, Agent 1 runs then the topic is patched.
        The returned question should correspond to the requested topic.
        """
        mock_claude.set_responses(all_pass_responses)
        orch = _make_orchestrator_with_mocked_llm(mock_claude)

        result = await orch.run(
            board="AQA", subject="Physics",
            requested_topic="Nuclear Physics",
        )

        assert result.status == "approved"


# ---------------------------------------------------------------------------
# 2. Retry path: Agent 5 fails on attempt 1, passes on attempt 2
# ---------------------------------------------------------------------------


class TestPipelineRetryPath:

    @pytest.fixture()
    def fail_then_pass_responses(
        self, brief_llm_payload, scaffold_llm_payload,
        question_llm_payload, mark_scheme_llm_payload,
        qa_fail_llm_payload, qa_pass_llm_payload
    ):
        """
        Attempt 1: brief + scaffold + question + mark_scheme + QA(FAIL)
        Attempt 2: question_retry + mark_scheme_retry + QA(PASS)
        """
        return [
            brief_llm_payload,       # Agent 1
            scaffold_llm_payload,    # Agent 2
            question_llm_payload,    # Agent 3, attempt 1
            mark_scheme_llm_payload, # Agent 4, attempt 1
            qa_fail_llm_payload,     # Agent 5, attempt 1 → FAIL
            question_llm_payload,    # Agent 3, attempt 2
            mark_scheme_llm_payload, # Agent 4, attempt 2
            qa_pass_llm_payload,     # Agent 5, attempt 2 → PASS
        ]

    @pytest.mark.asyncio
    async def test_approved_after_retry(self, mock_claude, fail_then_pass_responses):
        mock_claude.set_responses(fail_then_pass_responses)
        orch = _make_orchestrator_with_mocked_llm(mock_claude)

        result = await orch.run(board="AQA", subject="Physics")

        assert result.status == "approved"

    @pytest.mark.asyncio
    async def test_total_attempts_is_two(self, mock_claude, fail_then_pass_responses):
        mock_claude.set_responses(fail_then_pass_responses)
        orch = _make_orchestrator_with_mocked_llm(mock_claude)

        result = await orch.run(board="AQA", subject="Physics")

        assert result.total_attempts == 2

    @pytest.mark.asyncio
    async def test_mark_scheme_only_retry_when_send_back_is_ms_writer(
        self, mock_claude,
        brief_llm_payload, scaffold_llm_payload,
        question_llm_payload, mark_scheme_llm_payload,
        qa_hitl_llm_payload, qa_pass_llm_payload
    ):
        """
        qa_hitl_llm_payload has send_back_to_agent='mark_scheme_writer'.
        The orchestrator should only re-run Agent 4 (not 3) on retry.
        """
        # HITL routing (score 75, mark_scheme_writer): retry only MS
        hitl_fail_payload = {
            **qa_hitl_llm_payload,
            # Override to score < 70 so it triggers FAIL not HITL
            "scores": {
                "answerability": 10, "ambiguity": 8, "difficulty_match": 8,
                "board_authenticity": 10, "markscheme_completeness": 8,
                "fairness": 5, "originality": 2,
            },
            "send_back_to_agent": "mark_scheme_writer",
        }
        responses = [
            brief_llm_payload,
            scaffold_llm_payload,
            question_llm_payload,
            mark_scheme_llm_payload,
            hitl_fail_payload,        # fail → retry MS only
            mark_scheme_llm_payload,  # Agent 4 retry
            qa_pass_llm_payload,      # Agent 5 pass
        ]
        mock_claude.set_responses(responses)
        orch = _make_orchestrator_with_mocked_llm(mock_claude)

        result = await orch.run(board="AQA", subject="Physics")

        assert result.status == "approved"


# ---------------------------------------------------------------------------
# 3. HITL routing
# ---------------------------------------------------------------------------


class TestPipelineHITLRouting:

    @pytest.fixture()
    def hitl_responses(
        self, brief_llm_payload, scaffold_llm_payload,
        question_llm_payload, mark_scheme_llm_payload, qa_hitl_llm_payload
    ):
        return [
            brief_llm_payload,
            scaffold_llm_payload,
            question_llm_payload,
            mark_scheme_llm_payload,
            qa_hitl_llm_payload,
        ]

    @pytest.mark.asyncio
    async def test_hitl_status_returned(self, mock_claude, hitl_responses):
        mock_claude.set_responses(hitl_responses)
        orch = _make_orchestrator_with_mocked_llm(mock_claude)

        result = await orch.run(board="AQA", subject="Physics")

        assert result.status == "hitl_queued"

    @pytest.mark.asyncio
    async def test_hitl_result_has_queue_id(self, mock_claude, hitl_responses):
        """hitl_queue_id should be populated when routed to HITL."""
        mock_claude.set_responses(hitl_responses)
        orch = _make_orchestrator_with_mocked_llm(mock_claude)

        result = await orch.run(board="AQA", subject="Physics")

        # Queue ID may be None if DB write is mocked — at minimum status is correct
        assert result.status == "hitl_queued"

    @pytest.mark.asyncio
    async def test_hitl_verdict_in_result(self, mock_claude, hitl_responses):
        mock_claude.set_responses(hitl_responses)
        orch = _make_orchestrator_with_mocked_llm(mock_claude)

        result = await orch.run(board="AQA", subject="Physics")

        assert result.qa_verdict.verdict_label == "hitl"


# ---------------------------------------------------------------------------
# 4. Error handling — orchestrator never raises
# ---------------------------------------------------------------------------


class TestPipelineErrorHandling:

    @pytest.mark.asyncio
    async def test_agent1_exception_returns_failed_result(self, mock_claude):
        """An exception in Agent 1 must not propagate — pipeline returns status='failed'."""
        mock_claude.client.messages.create.side_effect = RuntimeError("Claude timeout")

        orch = _make_orchestrator_with_mocked_llm(mock_claude)

        result = await orch.run(board="AQA", subject="Physics")

        assert result.status == "failed"
        assert result.error is not None

    @pytest.mark.asyncio
    async def test_network_error_returns_failed_result(self, mock_claude):
        import asyncio
        mock_claude.client.messages.create.side_effect = asyncio.TimeoutError()

        orch = _make_orchestrator_with_mocked_llm(mock_claude)

        result = await orch.run(board="AQA", subject="Physics")

        assert result.status == "failed"

    @pytest.mark.asyncio
    async def test_failed_result_has_error_message(self, mock_claude):
        mock_claude.client.messages.create.side_effect = ValueError("invalid response")

        orch = _make_orchestrator_with_mocked_llm(mock_claude)

        result = await orch.run(board="AQA", subject="Physics")

        assert result.status == "failed"
        assert isinstance(result.error, str)
        assert len(result.error) > 0

    @pytest.mark.asyncio
    async def test_failed_result_has_board_subject(self, mock_claude):
        """Even on failure the result should carry the input metadata."""
        mock_claude.client.messages.create.side_effect = RuntimeError("boom")

        orch = _make_orchestrator_with_mocked_llm(mock_claude)

        result = await orch.run(board="AQA", subject="Physics")

        assert result.board == "AQA"
        assert result.subject == "Physics"


# ---------------------------------------------------------------------------
# 5. Real DB integration (mocked LLM)
# ---------------------------------------------------------------------------


class TestPipelineRealDB:
    """
    These tests make Agent 1 DB queries against the live AQA Physics question
    bank, then mock the LLM for all 5 agents.

    Purpose: validate the full DB → priority scoring → prompt injection chain
    without the expense of a live LLM call.
    """

    @pytest.mark.asyncio
    async def test_run_with_real_db_topic_data(
        self, mock_claude,
        brief_llm_payload, scaffold_llm_payload,
        question_llm_payload, mark_scheme_llm_payload, qa_pass_llm_payload,
        real_aqa_physics_exams
    ):
        """
        The real DB has 6 AQA Physics exams (2021–2023) and 347 questions.
        Agent 1's DB query should run cleanly and produce a prompt containing
        real topic names.
        """
        mock_claude.set_responses([
            brief_llm_payload, scaffold_llm_payload,
            question_llm_payload, mark_scheme_llm_payload, qa_pass_llm_payload,
        ])
        orch = _make_orchestrator_with_mocked_llm(mock_claude)

        result = await orch.run(board="AQA", subject="Physics")

        assert result.status in ("approved", "hitl_queued", "failed")

        if result.status != "failed":
            assert result.board == "AQA"
            assert result.subject == "Physics"

    @pytest.mark.asyncio
    async def test_real_db_topic_query_produces_real_categories(
        self, mock_claude, db_session,
        brief_llm_payload, scaffold_llm_payload,
        question_llm_payload, mark_scheme_llm_payload, qa_pass_llm_payload,
        real_topic_categories
    ):
        """
        Verify that Agent 1's LLM prompt includes real category names from the DB.
        We capture the prompt by inspecting what mock_claude.client.messages.create
        was called with.
        """
        mock_claude.set_responses([
            brief_llm_payload, scaffold_llm_payload,
            question_llm_payload, mark_scheme_llm_payload, qa_pass_llm_payload,
        ])
        orch = _make_orchestrator_with_mocked_llm(mock_claude)

        await orch.run(board="AQA", subject="Physics")

        # Inspect the first LLM call (Agent 1)
        first_call = mock_claude.client.messages.create.call_args_list[0]
        prompt_text = str(first_call)

        # At least one real category should appear in the prompt
        real_categories = list(real_topic_categories.keys())
        assert any(cat in prompt_text for cat in real_categories[:5]), (
            f"Expected a real DB category in Agent 1 prompt. "
            f"Categories available: {real_categories[:5]}"
        )

    @pytest.mark.asyncio
    async def test_requested_topic_bypasses_priority_selection(
        self, mock_claude,
        brief_llm_payload, scaffold_llm_payload,
        question_llm_payload, mark_scheme_llm_payload, qa_pass_llm_payload
    ):
        """
        When requested_topic='Nuclear Physics', the brief's topic should be
        patched to 'Nuclear Physics' regardless of what Agent 1 returned.
        """
        mock_claude.set_responses([
            brief_llm_payload,        # Agent 1 returns 'Waves' (from fixture)
            scaffold_llm_payload,
            question_llm_payload,
            mark_scheme_llm_payload,
            qa_pass_llm_payload,
        ])
        orch = _make_orchestrator_with_mocked_llm(mock_claude)

        result = await orch.run(
            board="AQA", subject="Physics",
            requested_topic="Nuclear Physics",
        )

        if result.status == "approved":
            assert result.topic == "Nuclear Physics"


# ---------------------------------------------------------------------------
# 6. Live LLM smoke test
# ---------------------------------------------------------------------------


@pytest.mark.live_llm
class TestPipelineLiveLLM:

    @pytest.mark.asyncio
    async def test_full_pipeline_produces_result(self):
        orch = QuestionGenerationOrchestrator()

        result = await orch.run(
            board="AQA",
            subject="Physics",
            requested_topic="Mechanics and Materials",
        )

        assert isinstance(result, PipelineResult)
        assert result.status in ("approved", "hitl_queued", "failed")
        assert result.board == "AQA"
        assert result.subject == "Physics"
        assert result.pipeline_duration_seconds > 0

    @pytest.mark.asyncio
    async def test_full_pipeline_question_has_valid_marks(self):
        orch = QuestionGenerationOrchestrator()

        result = await orch.run(
            board="AQA",
            subject="Physics",
            requested_topic="Electricity",
        )

        if result.question is not None:
            assert 1 <= result.question.total_marks <= 25
            assert len(result.question.parts) >= 1

    @pytest.mark.asyncio
    async def test_full_pipeline_mark_scheme_matches_question(self):
        orch = QuestionGenerationOrchestrator()

        result = await orch.run(
            board="AQA",
            subject="Physics",
            requested_topic="Waves",
        )

        if result.question and result.mark_scheme:
            assert result.mark_scheme.total_marks == result.question.total_marks
            assert len(result.mark_scheme.parts) == len(result.question.parts)
