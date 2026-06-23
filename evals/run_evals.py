"""Run all three eval types and print a combined report.

    python -m evals.run_evals

Eval types:
    1. Programmatic assertions (offline)
    2. LLM-as-judge (requires OPENROUTER_API_KEY, skipped otherwise)
    3. Tool-call correctness (offline)
"""

from __future__ import annotations

from evals import eval_assertions, eval_llm_judge, eval_tool_calls


def main() -> None:
    print("\n########## Eval 1: programmatic assertions ##########")
    assertions_ok = eval_assertions.run()

    print("\n########## Eval 3: tool-call correctness ##########")
    tool_calls_ok = eval_tool_calls.run()

    print("\n########## Eval 2: LLM-as-judge ##########")
    judge_ok = eval_llm_judge.run()

    print("\n================= EVAL SUMMARY =================")
    print(f"Programmatic assertions : {'PASS' if assertions_ok else 'FAIL'}")
    print(f"Tool-call correctness   : {'PASS' if tool_calls_ok else 'FAIL'}")
    print(f"LLM-as-judge            : {'PASS' if judge_ok else 'FAIL (or skipped->pass)'}")

    if not (assertions_ok and tool_calls_ok and judge_ok):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
