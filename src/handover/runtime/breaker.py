"""The circuit breaker (BUDGET-06): it opens after consecutive failed requests.

Only a request that failed because the model was unavailable or its reply stayed invalid
counts. Any other end resets the streak. Once open, the breaker stays open for the run.
"""

COUNTED_CAUSES = frozenset({"model_unavailable", "schema_invalid"})


class CircuitBreaker:
    def __init__(self, threshold: int) -> None:
        if threshold < 1:
            raise ValueError("the breaker threshold must be at least 1")
        self.threshold = threshold
        self.streak = 0
        self.longest = 0
        self.is_open = False

    def record(self, outcome: str, cause: str | None) -> bool:
        """Count one request end. Returns True only when this end opens the breaker."""
        if outcome == "failed" and cause in COUNTED_CAUSES:
            self.streak += 1
        else:
            self.streak = 0
        self.longest = max(self.longest, self.streak)
        if not self.is_open and self.streak >= self.threshold:
            self.is_open = True
            return True
        return False
