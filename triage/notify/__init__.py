"""The notifier: checks the result, then sends it to each chat platform.

It runs after the agent, in its own process. It is the only part that holds webhooks.
"""
