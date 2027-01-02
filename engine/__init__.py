"""Core scheduling engine package.

Deliberately independent of any LLM, frontend or framework: it reads
structured institutional data, runs a scheduling algorithm, validates the
result against the hard constraints and returns schedule rows plus
diagnostics (requirements PDF, section 17).
"""
