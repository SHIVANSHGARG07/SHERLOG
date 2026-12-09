"""checkout-api — the victim service. Not part of the `sherlog` package on purpose.

Design §8.1: this is a separate process with its own image. The agent must never import
the thing it diagnoses, or "the product worked" and "the victim worked" become the same
statement.
"""
