"""Semantic LLM layer: contract, context, idempotent cache and dry-run adapter.

Paid provider calls stay disabled until the owner confirms provider, model and
budget.  ``fake`` mode is deterministic and never touches the network.
"""
