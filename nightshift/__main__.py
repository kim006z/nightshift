"""Command line entry point.

    python -m nightshift run alert-001
    python -m nightshift run --all
    python -m nightshift evaluate
    python -m nightshift replay docs/runs/alert-001.json
    python -m nightshift scenarios --dump docs/scenarios
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys

from .config import Budgets, Settings
from .llm import ModelError
from .orchestrator import Coordinator
from . import scenarios as scenario_lib


def _settings_from(args) -> Settings:
    settings = Settings()
    settings.offline = bool(getattr(args, "offline", False))
    if args.model:
        settings.model = args.model
    if getattr(args, "trace_dir", None):
        settings.trace_dir = args.trace_dir
    settings.budgets = Budgets(max_steps=getattr(args, "max_steps", None) or 6,
                               max_seconds=getattr(args, "max_seconds", None) or 240.0)
    return settings


def _print_case(result) -> None:
    payload = result.to_dict()
    print(f"\n=== {payload['case_id']} — {payload['phase']} — action: {payload['action_class']}")
    if payload["hypothesis"]:
        print(f"hypothesis ({payload['confidence']:.2f}): {payload['hypothesis']}")
    for event in payload["trace"]:
        kind = event["kind"]
        if kind == "tool":
            status = "ok" if event.get("ok") else f"ERR {event.get('error')}"
            print(f"  [{event['t']:>6.2f}s] tool {event['tool']}({event.get('args')}) -> {status}")
        elif kind == "model":
            print(f"  [{event['t']:>6.2f}s] model {event['agent']}: {event.get('tokens_in', 0)}+{event.get('tokens_out', 0)} tok, {event.get('latency_ms', 0)} ms")
        elif kind in ("decision", "guardrail", "approval", "escalation", "degraded"):
            detail = event.get("reason") or event.get("problems") or event.get("detail") or ""
            print(f"  [{event['t']:>6.2f}s] {kind}: {event.get('decision') or event.get('action') or ''} {detail}")
    memo = payload.get("memo") or {}
    if memo:
        print(f"\n  handover: {memo.get('title')}\n  {memo.get('summary')}")
    print(f"  tokens {payload['tokens']}, model calls {payload['model_calls']}, "
          f"tool calls {payload['tool_calls']}, {payload['elapsed_s']}s")


def _save_run(result, trace_dir: str) -> pathlib.Path:
    target = pathlib.Path(trace_dir)
    target.mkdir(parents=True, exist_ok=True)
    path = target / f"{result.case_id}.json"
    path.write_text(json.dumps(result.to_dict(), indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="nightshift")
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="handle one case, or every scenario")
    run.add_argument("case", nargs="?", help="scenario id, e.g. alert-001")
    run.add_argument("--all", action="store_true")
    run.add_argument("--model")
    run.add_argument("--offline", action="store_true")
    run.add_argument("--trace-dir", default="docs/runs")
    run.add_argument("--max-steps", type=int)
    run.add_argument("--max-seconds", type=float)

    evaluate = sub.add_parser("evaluate", help="run every scenario and score it")
    evaluate.add_argument("--model")
    evaluate.add_argument("--out", default="docs/eval.md")
    evaluate.add_argument("--trace-dir", default="docs/runs")

    replay = sub.add_parser("replay", help="replay a recorded run")
    replay.add_argument("path")

    dump = sub.add_parser("scenarios", help="scenario utilities")
    dump.add_argument("--dump", metavar="DIR")

    args = parser.parse_args(argv)

    if args.command == "scenarios":
        if args.dump:
            paths = scenario_lib.dump(args.dump)
            print(f"wrote {len(paths)} scenarios to {args.dump}")
        else:
            for item in scenario_lib.load_all():
                print(f"{item['id']}: {item['title']}  (expected: {item['expected']['action']})")
        return 0

    if args.command == "replay":
        events = json.loads(pathlib.Path(args.path).read_text(encoding="utf-8"))
        print(f"{events['case_id']}: {events['phase']} — {events['action_class']}")
        for event in events["trace"]:
            print(f"  [{event['t']:>6.2f}s] {event['kind']:<12} {event.get('agent', '')} "
                  f"{event.get('tool', '')} {event.get('reason', '') or event.get('detail', '')}")
        return 0

    if args.command == "evaluate":
        from .evaluate import evaluate_all
        settings = _settings_from(args)
        report = evaluate_all(settings, trace_dir=args.trace_dir)
        text = report["markdown"]
        pathlib.Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        pathlib.Path(args.out).write_text(text, encoding="utf-8")
        print(text)
        return 0 if report["wrong"] == 0 else 1

    # run
    settings = _settings_from(args)
    coordinator = Coordinator(settings)
    if args.all:
        results = []
        for item in scenario_lib.load_all():
            try:
                result = coordinator.run(item)
            except ModelError as exc:
                print(f"{item['id']}: model error {exc}")
                continue
            _print_case(result)
            _save_run(result, args.trace_dir)
            results.append(result)
        correct = sum(1 for r, s in zip(results, scenario_lib.load_all()) if r.action_class == s["expected"]["action"])
        print(f"\n{correct}/{len(results)} matched the expected action class")
        return 0
    if not args.case:
        parser.error("give a scenario id or --all")
    item = scenario_lib.load(args.case)
    result = coordinator.run(item)
    _print_case(result)
    path = _save_run(result, args.trace_dir)
    print(f"  trace: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
