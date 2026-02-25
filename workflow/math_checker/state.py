"""State for math checker workflow. Accepts basic workflow output plus check results."""

from typing import TypedDict, Optional, Any


class MathCheckerState(TypedDict, total=False):
    """Input: basic workflow state. Output: same + all_correct and checks."""
    num1: float
    num2: float
    add_result: Optional[float]
    subtract_result: Optional[float]
    multiply_result: Optional[float]
    divide_result: Optional[Any]  # float or "Cannot divide by zero"
    step: str
    all_correct: bool
    checks: dict
