"""
CLI entry point for the AI question-generation pipeline.

Usage
-----
Run a single pipeline (auto-select topic):
    python run_pipeline.py --board AQA --subject Physics

Pin to a specific topic:
    python run_pipeline.py --board AQA --subject Physics --topic "Waves"

Include a tier (GCSE):
    python run_pipeline.py --board Edexcel --subject Biology --tier Higher

Pretty-print the generated question and mark scheme:
    python run_pipeline.py --board AQA --subject Physics --print

Run N pipelines in sequence:
    python run_pipeline.py --board AQA --subject Physics --runs 5
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv
load_dotenv()

from generative_agents.pipeline_orchestrator import (
    PipelineResult,
    QuestionGenerationOrchestrator,
)


# ---------------------------------------------------------------------------
# Formatting helpers
# ---------------------------------------------------------------------------

def _print_result(result: PipelineResult) -> None:
    """Pretty-print a PipelineResult to stdout."""
    bar = "=" * 70

    print(f"\n{bar}")
    print(f"  PIPELINE RESULT — {result.status.upper()}")
    print(bar)
    print(f"  Board   : {result.board}")
    print(f"  Subject : {result.subject}")
    print(f"  Tier    : {result.tier or '—'}")
    print(f"  Topic   : {result.topic or '—'}")
    print(f"  Attempts: {result.total_attempts}")
    print(f"  Duration: {result.pipeline_duration_seconds:.1f}s")
    print(f"  MLflow  : {result.mlflow_run_id}")

    if result.qa_verdict:
        v = result.qa_verdict
        print(f"\n  QA Score : {v.total_score}/100  ({v.verdict_label.upper()})")
        if v.rejection_reasons:
            print("  Issues   :")
            for r in v.rejection_reasons:
                print(f"    • {r}")

    if result.hitl_queue_id:
        print(f"\n  HITL queue id: {result.hitl_queue_id}")

    if result.error:
        print(f"\n  ERROR: {result.error}")

    if result.question:
        q = result.question
        print(f"\n{'-' * 70}")
        print("  QUESTION")
        print(f"{'-' * 70}")
        stem = textwrap.fill(q.question_stem, width=68, initial_indent="  ",
                             subsequent_indent="  ")
        print(stem)
        for part in q.parts:
            marks = f"[{part.marks} mark{'s' if part.marks != 1 else ''}]"
            print(f"\n  {part.part_label} {marks}")
            wrapped = textwrap.fill(part.text, width=66,
                                    initial_indent="    ",
                                    subsequent_indent="    ")
            print(wrapped)
            if getattr(part, "diagram_needed", False):
                print(f"    [Diagram required: {part.diagram_description}]")

    if result.mark_scheme:
        ms = result.mark_scheme
        print(f"\n{'-' * 70}")
        print("  MARK SCHEME")
        print(f"{'-' * 70}")
        for part in ms.parts:
            print(f"\n  {part.part_label}  ({part.part_total_marks} marks)")
            if part.is_levels_based and part.levels:
                for level in part.levels:
                    print(f"    Level {level.level} ({level.mark_range}): "
                          f"{level.descriptor}")
            else:
                for i, mp in enumerate(part.mark_points, 1):
                    print(f"    {i}. {mp}")

    print(f"\n{bar}\n")


# ---------------------------------------------------------------------------
# Core runner
# ---------------------------------------------------------------------------

async def _run_once(
    board: str,
    subject: str,
    tier: str | None,
    topic: str | None,
    print_result: bool,
) -> PipelineResult:
    orchestrator = QuestionGenerationOrchestrator()
    result = await orchestrator.run(
        board=board,
        subject=subject,
        tier=tier,
        requested_topic=topic,
    )

    if print_result:
        _print_result(result)
    else:
        # Minimal one-line summary
        qa_score = (
            f"QA {result.qa_verdict.total_score}/100"
            if result.qa_verdict else "no QA score"
        )
        print(
            f"[{result.status.upper():12s}] "
            f"{result.board} {result.subject} | "
            f"{result.topic or 'auto'} | "
            f"{qa_score} | "
            f"{result.pipeline_duration_seconds:.1f}s | "
            f"run={result.mlflow_run_id[:8]}"
        )

    return result


async def _run_many(
    board: str,
    subject: str,
    tier: str | None,
    topic: str | None,
    runs: int,
    print_result: bool,
) -> list[PipelineResult]:
    results: list[PipelineResult] = []
    for i in range(1, runs + 1):
        print(f"\n--- Run {i}/{runs} ---")
        r = await _run_once(board, subject, tier, topic, print_result)
        results.append(r)

    approved = sum(1 for r in results if r.status == "approved")
    hitl     = sum(1 for r in results if r.status == "hitl_queued")
    failed   = sum(1 for r in results if r.status == "failed")

    print(f"\n{'=' * 50}")
    print(f"  Summary ({runs} run{'s' if runs > 1 else ''})")
    print(f"  Approved    : {approved}")
    print(f"  HITL queued : {hitl}")
    print(f"  Failed      : {failed}")
    avg_duration = sum(r.pipeline_duration_seconds for r in results) / len(results)
    print(f"  Avg duration: {avg_duration:.1f}s")
    print(f"{'=' * 50}\n")

    return results


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run the AI exam question generation pipeline.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument(
        "--board", required=True,
        help="Exam board (e.g. AQA, Edexcel, OCR)",
    )
    parser.add_argument(
        "--subject", required=True,
        help="Subject (e.g. Physics, Biology, Economics)",
    )
    parser.add_argument(
        "--tier", default=None,
        help="Optional tier (e.g. Higher, Foundation, A2)",
    )
    parser.add_argument(
        "--topic", default=None,
        help="Pin to a specific topic; otherwise Agent 1 chooses automatically",
    )
    parser.add_argument(
        "--runs", type=int, default=1,
        help="Number of pipeline runs to execute (default: 1)",
    )
    parser.add_argument(
        "--print", dest="print_result", action="store_true",
        help="Pretty-print the full question and mark scheme",
    )
    parser.add_argument(
        "--json", dest="output_json", action="store_true",
        help="Write the final PipelineResult as JSON to stdout",
    )

    args = parser.parse_args()

    if args.runs == 1:
        result = asyncio.run(
            _run_once(args.board, args.subject, args.tier, args.topic,
                      args.print_result)
        )
        if args.output_json:
            print(result.model_dump_json(indent=2))
        sys.exit(0 if result.status != "failed" else 1)
    else:
        results = asyncio.run(
            _run_many(args.board, args.subject, args.tier, args.topic,
                      args.runs, args.print_result)
        )
        if args.output_json:
            print(json.dumps([r.model_dump(mode="json") for r in results], indent=2))
        any_failed = any(r.status == "failed" for r in results)
        sys.exit(1 if any_failed else 0)


if __name__ == "__main__":
    main()
