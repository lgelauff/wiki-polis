"""Domain errors for participant statement commands."""


class StatementQuotaExceeded(RuntimeError):
    pass


class NewStatementsClosed(RuntimeError):
    """The organizer closed new statements (#304 part a); rewordings are still accepted."""


class UnknownParentStatement(ValueError):
    pass


class MetaStatementNotRewordable(ValueError):
    """A meta statement is the organizer's wording; no improvements (owner, 2026-09-24)."""


class StatementPreparationUnavailable(RuntimeError):
    """The upstream session failed before a statement POST was attempted."""


class DerivativeSimilarityTooLow(RuntimeError):
    def __init__(self, *, model: str | None, similarity: float | None,
                 threshold: float):
        super().__init__('The wording is too far from its parent statement.')
        self.model = model
        self.similarity = similarity
        self.threshold = threshold
