"""
fb_read_rules.py — Tool 1 (customer context)
Reads business/data/rules.md and returns the full text.
"""

# import @tool + obj from the agent's tool registry
from shared.tools.base import tool, obj

try:
    from .fb_common import RULES_PATH
except ImportError:
    from fb_common import RULES_PATH


@tool(
    name="fb_read_rules",
    description=(
        "Read all business rules (store hours, delivery, payment, return, warranty). "
        "Always check this before confirming any policy info to the customer."
    ),
    input_schema={"type": "object", "properties": {}, "additionalProperties": False},
)
def fb_read_rules():
    """Returns the full rules.md text."""
    with open(RULES_PATH, encoding="utf-8") as f:
        return f.read()
