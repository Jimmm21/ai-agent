"""
Math Checker (standalone entry point).

The math checker agent runs **inside** basic_workflow:
  input → calculate → math_checker → output → END

Use this module only to run the checker on an existing state (e.g. for re-checking).
To run the full flow with the agent inside, use: basic_workflow.run_workflow(num1, num2)
"""

from langgraph.graph import StateGraph, END
from workflow.math_checker import MathCheckerState, check_node


def create_math_checker_workflow() -> StateGraph:
    """Linear workflow: START -> check -> END."""
    workflow = StateGraph(MathCheckerState)
    workflow.add_node("check", check_node)
    workflow.set_entry_point("check")
    workflow.add_edge("check", END)
    return workflow


def run_workflow(basic_state: MathCheckerState) -> dict:
    """
    Run the math checker on the output state from the basic workflow.

    Args:
        basic_state: State from basic_workflow.run_workflow(num1, num2)

    Returns:
        State with all_correct (bool) and checks (dict of operation -> bool)
    """
    app = create_math_checker_workflow().compile()
    return app.invoke(basic_state)


def run_basic_then_check(num1: float, num2: float) -> dict:
    """
    Run basic math workflow then verify results with math checker.
    """
    from workflow.basic_workflow import run_workflow as run_basic
    basic_state = run_basic(num1, num2)
    return run_workflow(basic_state)


if __name__ == "__main__":
    from workflow.basic_workflow import run_workflow as run_basic

    print("Run basic workflow (10, 5), then check results:\n")
    basic_state = run_basic(10, 5)
    result = run_workflow(basic_state)
    print(f"\nChecker result: all_correct={result['all_correct']}, checks={result['checks']}")
