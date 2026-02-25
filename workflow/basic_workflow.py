"""
Basic Math Workflow Example

This is a super simple LangGraph workflow that demonstrates:
- Accepting 2 numbers as input
- Performing 4 basic math operations (add, subtract, multiply, divide)
- A math checker agent inside the workflow that verifies the calculation
- Linear flow: input → calculate → math_checker (agent) → output
"""

from langgraph.graph import StateGraph, END
from workflow.basic import (
    WorkflowState,
    input_node,
    calculate_node,
    output_node,
)
from workflow.math_checker import check_node as math_checker_agent


def create_basic_workflow() -> StateGraph:
    """
    Creates a simple math calculator workflow with an internal math checker agent.

    Flow: START → input → calculate → math_checker (agent) → output → END
    """
    workflow = StateGraph(WorkflowState)

    workflow.add_node("input", input_node)
    workflow.add_node("calculate", calculate_node)
    workflow.add_node("math_checker", math_checker_agent)  # agent that checks calculation
    workflow.add_node("output", output_node)

    workflow.set_entry_point("input")
    workflow.add_edge("input", "calculate")
    workflow.add_edge("calculate", "math_checker")
    workflow.add_edge("math_checker", "output")
    workflow.add_edge("output", END)

    return workflow


def run_workflow(num1: float, num2: float) -> dict:
    """
    Execute the math workflow with two numbers.
    
    Args:
        num1: First number
        num2: Second number
        
    Returns:
        dict: The final state with all calculation results
    """
    print("\n" + "="*60)
    print("🚀 Starting Basic Math Workflow")
    print("="*60 + "\n")
    
    # Create the workflow
    workflow = create_basic_workflow()
    
    # Compile the workflow
    app = workflow.compile()
    
    initial_state: WorkflowState = {
        "num1": num1,
        "num2": num2,
        "add_result": None,
        "subtract_result": None,
        "multiply_result": None,
        "divide_result": None,
        "step": "started",
    }
    final_state = app.invoke(initial_state)

    print("\n" + "="*60)
    print("Workflow Complete!")
    print("="*60)
    print(f"Status: {final_state['step']}")
    if "all_correct" in final_state and final_state["all_correct"] is not None:
        print(f"Math checker: all correct = {final_state['all_correct']}")
    print()
    
    return final_state


if __name__ == "__main__":
    # Example 1: Basic calculation
    print("\n### Example 1: Calculate 10 and 5 ###")
    run_workflow(10, 5)
    
    print("\n\n")
    
    # Example 2: With decimal numbers
    print("\n### Example 2: Calculate 7.5 and 2.5 ###")
    run_workflow(7.5, 2.5)
    
    print("\n\n")
    
    # Example 3: Division by zero handling
    print("\n### Example 3: Division by zero (15 and 0) ###")
    run_workflow(15, 0)