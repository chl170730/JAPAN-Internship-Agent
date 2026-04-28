from app.core.frontier import Frontier
from app.core.models import CrawlCandidate


def test_frontier_pops_highest_priority_first() -> None:
    frontier = Frontier()
    frontier.push(CrawlCandidate(url="https://example.com/a", priority=0.2))
    frontier.push(CrawlCandidate(url="https://example.com/b", priority=0.9))
    frontier.push(CrawlCandidate(url="https://example.com/c", priority=0.5))

    assert frontier.pop().url == "https://example.com/b"
    assert frontier.pop().url == "https://example.com/c"
    assert frontier.pop().url == "https://example.com/a"


def test_frontier_dedupes_pending_urls() -> None:
    frontier = Frontier()
    frontier.push(CrawlCandidate(url="https://example.com/a", priority=0.2))
    frontier.push(CrawlCandidate(url="https://example.com/a", priority=0.9))

    assert len(frontier.snapshot()) == 1
