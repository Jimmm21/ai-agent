"""Check node: recomputes expected values and compares to basic workflow results."""

from .state import MathCheckerState


def check_node(state: MathCheckerState) -> MathCheckerState:
    """
    Verifies that add, subtract, multiply, divide match recomputed expected values.
    """
    num1 = state["num1"]
    num2 = state["num2"]
    checks = {}

    # Expected values
    expected_add = num1 + num2
    expected_sub = num1 - num2
    expected_mul = num1 * num2
    if num2 == 0:
        expected_div = "Cannot divide by zero"
    else:
        expected_div = num1 / num2

    # Compare (divide_result can be string or number)
    checks["add"] = state.get("add_result") == expected_add
    checks["subtract"] = state.get("subtract_result") == expected_sub
    checks["multiply"] = state.get("multiply_result") == expected_mul
    if num2 == 0:
        checks["divide"] = state.get("divide_result") == expected_div
    else:
        div = state.get("divide_result")
        try:
            checks["divide"] = div is not None and float(div) == expected_div
        except (TypeError, ValueError):
            checks["divide"] = False

    all_correct = all(checks.values())
    print(f"Math checker: {'All correct' if all_correct else 'Some checks failed'} -> {checks}")

    return {
        **state,
        "all_correct": all_correct,
        "checks": checks,
        "step": "checked",
    }
