"""Algorithm dispatch shared by the CLI and the backend API."""

import os

from engine import anneal_solver, cp_sat_solver

SUPPORTED_ALGORITHMS = {"cp-sat", "anneal"}


def default_algorithm():
    return os.environ.get("ENGINE_DEFAULT_ALGORITHM", "anneal").strip().lower()


def solve(ins, algorithm=None, time_limit=None):
    algorithm = (algorithm or default_algorithm()).strip().lower()
    if algorithm not in SUPPORTED_ALGORITHMS:
        raise ValueError(f"unsupported algorithm {algorithm!r}; use one of "
                         f"{', '.join(sorted(SUPPORTED_ALGORITHMS))}")
    module = cp_sat_solver if algorithm == "cp-sat" else anneal_solver
    return module.solve(ins, time_limit=time_limit)
