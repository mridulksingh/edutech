# save as: scripts/bootstrap_feedback_framework.py
import argparse
import sys
from typing import Any, Dict, List

import requests


def _get_json(resp: requests.Response) -> Any:
    resp.raise_for_status()
    return resp.json()


def get_or_create_project(base_url: str, timeout: int, name: str) -> Dict[str, Any]:
    projects = _get_json(requests.get(f"{base_url}/projects", timeout=timeout))
    for p in projects:
        if p.get("name") == name:
            return p

    payload = {
        "name": name,
        "description": "EdTech PDF ingestion feedback loop project",
        "eval_config": {
            "track": ["question_coverage", "question_numbering", "answer_alignment"],
            "thresholds": {"min_question_coverage": 0.98},
        },
        "webhook_rules": {},
    }
    r = requests.post(f"{base_url}/projects", json=payload, timeout=timeout)
    if r.status_code == 409:
        # created previously by another run
        projects = _get_json(requests.get(f"{base_url}/projects", timeout=timeout))
        for p in projects:
            if p.get("name") == name:
                return p
        r.raise_for_status()
    return _get_json(r)


def get_or_create_agent(
    base_url: str,
    timeout: int,
    project_id: str,
    name: str,
    eval_metrics: List[str],
    framework: str = "python",
    role: str = "worker",
) -> Dict[str, Any]:
    agents = _get_json(
        requests.get(f"{base_url}/projects/{project_id}/agents", timeout=timeout)
    )
    for a in agents:
        if a.get("name") == name:
            return a

    payload = {
        "name": name,
        "role": role,  # valid: worker | supervisor
        "framework": framework,
        "eval_metrics": eval_metrics,
    }
    return _get_json(
        requests.post(
            f"{base_url}/projects/{project_id}/agents",
            json=payload,
            timeout=timeout,
        )
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://localhost:8000")
    parser.add_argument("--timeout", type=int, default=12)
    parser.add_argument("--project-name", default="edtech-feedback")
    parser.add_argument("--qp-agent-name", default="edtech-qp-agent")
    parser.add_argument("--ms-agent-name", default="edtech-ms-agent")
    parser.add_argument("--tax-agent-name", default="edtech-tax-agent")
    args = parser.parse_args()

    base_url = args.base_url.rstrip("/")

    try:
        project = get_or_create_project(
            base_url=base_url, timeout=args.timeout, name=args.project_name
        )

        qp_agent = get_or_create_agent(
            base_url=base_url,
            timeout=args.timeout,
            project_id=project["id"],
            name=args.qp_agent_name,
            eval_metrics=[
                "question_coverage",
                "question_sequence",
                "duplicate_detection",
                "table_image_linkage",
            ],
        )

        ms_agent = get_or_create_agent(
            base_url=base_url,
            timeout=args.timeout,
            project_id=project["id"],
            name=args.ms_agent_name,
            eval_metrics=[
                "answer_coverage",
                "mark_alignment",
                "question_answer_match",
            ],
        )

        tax_agent = get_or_create_agent(
            base_url=base_url,
            timeout=args.timeout,
            project_id=project["id"],
            name=args.tax_agent_name,
            eval_metrics=[
                "taxonomy_coverage",
                "taxonomy_confidence_avg",
                "taxonomy_low_conf_rate",
                "taxonomy_schema_violation_rate",
                "taxonomy_error_rate",
            ],
        )
    except requests.RequestException as e:
        print(f"API error: {e}", file=sys.stderr)
        return 1

    print("\n# Add to .env")
    print(f"FEEDBACK_FRAMEWORK_API_URL={base_url}")
    print(f"FEEDBACK_FRAMEWORK_PROJECT_ID={project['id']}")
    print(f"FEEDBACK_FRAMEWORK_AGENT_ID_QP={qp_agent['id']}")
    print(f"FEEDBACK_FRAMEWORK_AGENT_ID_MS={ms_agent['id']}")
    print(f"FEEDBACK_FRAMEWORK_AGENT_ID_TAXONOMY={tax_agent['id']}")
    print("FEEDBACK_FRAMEWORK_TIMEOUT=12")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
