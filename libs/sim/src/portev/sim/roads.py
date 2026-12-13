"""The ways between the nodes along the edges of a scenario.

The travel matrix says how far and how long the shortest way from one node to
another is, and nothing of which nodes it passes. A browser moves a vehicle
along the nodes it is told of, so for every way a vehicle sets out on the nodes
are found again here: the shortest way by distance, which is how the matrix
measured its ways.
"""

from __future__ import annotations

import heapq
from collections.abc import Iterable

from portev.domain import Edge, EdgeDirection


class Roads:
    """The edges of a scenario as the ways a vehicle may take.

    Also the shortest way between two nodes, found again for each way a
    vehicle is told to go.
    """

    __slots__ = ("_onward", "_ways")

    def __init__(self, edges: Iterable[Edge]) -> None:
        self._onward: dict[str, list[tuple[str, float]]] = {}
        for edge in edges:
            self._onward.setdefault(edge.from_node, []).append((edge.to_node, edge.distance_km))
            if edge.direction is EdgeDirection.BIDIRECTIONAL:
                self._onward.setdefault(edge.to_node, []).append((edge.from_node, edge.distance_km))
        self._ways: dict[tuple[str, str], list[str]] = {}

    def way(self, from_node: str, to_node: str) -> list[str]:
        """The nodes passed from one to the other, the first and the last among them.

        Just the two of them when the edges do not join them.
        """
        found = self._ways.get((from_node, to_node))
        if found is None:
            found = self._shortest(from_node, to_node)
            self._ways[from_node, to_node] = found
        return found

    def _shortest(self, from_node: str, to_node: str) -> list[str]:
        best = {from_node: 0.0}
        before: dict[str, str] = {}
        heap = [(0.0, from_node)]
        while heap:
            so_far, at = heapq.heappop(heap)
            if at == to_node:
                break
            if so_far > best[at]:
                # Reached by a shorter way since this was put on.
                continue
            for on_to, length in self._onward.get(at, ()):
                reached = so_far + length
                if on_to not in best or reached < best[on_to]:
                    best[on_to] = reached
                    before[on_to] = at
                    heapq.heappush(heap, (reached, on_to))
        if to_node not in best:
            return [from_node, to_node]
        passed = [to_node]
        while passed[-1] != from_node:
            passed.append(before[passed[-1]])
        return passed[::-1]
