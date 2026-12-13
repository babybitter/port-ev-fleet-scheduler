"""The policies that decide what the vehicles are given, and how they are found by name.

A policy is asked at every decision point of a run (``Dispatcher``, in the
simulation kernel). The ladder, each rung compared with the one before:

- ``fcfs_baseline``: the fixed baseline of the data set, the anchor.
- ``rolling_heuristic``, ``joint_rolling``, ``cpsat_rolling`` and ``rl_policy``
  are yet to come.

A policy is started by name: ``make("fcfs_baseline")`` makes one ready to be
asked in a run, and ``names()`` says which can be.
"""

from portev.dispatch.fcfs import FcfsBaseline, first_come_first_served, ranked
from portev.dispatch.registry import POLICIES, Registry, UnknownPolicy, make, names, register
from portev.sim.decisions import Dispatcher

__all__ = [
    "POLICIES",
    "Dispatcher",
    "FcfsBaseline",
    "Registry",
    "UnknownPolicy",
    "first_come_first_served",
    "make",
    "names",
    "ranked",
    "register",
]
