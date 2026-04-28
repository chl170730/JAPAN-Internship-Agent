from __future__ import annotations

import heapq
from dataclasses import dataclass, field

from app.core.models import CrawlCandidate


@dataclass(order=True)
class _QueueItem:
    sort_key: tuple[float, int] = field(init=False)
    priority: float
    sequence: int
    candidate: CrawlCandidate = field(compare=False)

    def __post_init__(self) -> None:
        self.sort_key = (-self.priority, self.sequence)


class Frontier:
    def __init__(self) -> None:
        self._heap: list[_QueueItem] = []
        self._sequence = 0
        self._seen_pending: set[str] = set()

    def push(self, candidate: CrawlCandidate) -> None:
        if candidate.url in self._seen_pending:
            return
        self._seen_pending.add(candidate.url)
        self._sequence += 1
        heapq.heappush(self._heap, _QueueItem(priority=candidate.priority, sequence=self._sequence, candidate=candidate))

    def extend(self, candidates: list[CrawlCandidate]) -> None:
        for candidate in candidates:
            self.push(candidate)

    def pop(self) -> CrawlCandidate | None:
        while self._heap:
            item = heapq.heappop(self._heap)
            self._seen_pending.discard(item.candidate.url)
            return item.candidate
        return None

    def empty(self) -> bool:
        return not self._heap

    def snapshot(self) -> list[CrawlCandidate]:
        return [item.candidate for item in sorted(self._heap)]
