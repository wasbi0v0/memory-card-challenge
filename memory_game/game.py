from dataclasses import dataclass, field
from typing import Literal

FIRST_LEVEL_SIZE = 5
Phase = Literal["memorizing", "answering", "result"]


@dataclass(frozen=True, slots=True)
class LevelResult:
    correct_order: tuple[str, ...]
    chosen_order: tuple[str, ...]
    elapsed_ms: int

    @property
    def card_count(self) -> int:
        return len(self.correct_order)

    @property
    def score(self) -> int:
        return sum(correct == chosen for correct, chosen in zip(self.correct_order, self.chosen_order))

    @property
    def passed(self) -> bool:
        return self.chosen_order == self.correct_order

    @property
    def first_error(self) -> int | None:
        for position, (correct, chosen) in enumerate(zip(self.correct_order, self.chosen_order), start=1):
            if correct != chosen:
                return position
        return None


@dataclass(slots=True)
class Challenge:
    sequence: tuple[str, ...]
    started_at: float
    phase: Phase = field(default="memorizing", init=False)
    _choices: list[str] = field(default_factory=list, init=False)
    _results: list[LevelResult] = field(default_factory=list, init=False)

    @staticmethod
    def _validate_sequence(sequence: tuple[str, ...], size: int) -> None:
        if len(sequence) != size or len(set(sequence)) != size:
            raise ValueError(f"這關需要 {size} 張不同的牌。")

    @classmethod
    def start(cls, sequence: tuple[str, ...], *, now: float) -> "Challenge":
        cls._validate_sequence(sequence, FIRST_LEVEL_SIZE)
        return cls(sequence, now)

    @property
    def choices(self) -> tuple[str, ...]:
        return tuple(self._choices)

    @property
    def results(self) -> tuple[LevelResult, ...]:
        return tuple(self._results)

    @property
    def current_result(self) -> LevelResult | None:
        return self._results[-1] if self.phase == "result" else None

    @property
    def finished(self) -> bool:
        result = self.current_result
        return result is not None and not result.passed

    @property
    def highest_cleared(self) -> int:
        return max((result.card_count for result in self._results if result.passed), default=0)

    @property
    def total_elapsed_ms(self) -> int:
        return sum(result.elapsed_ms for result in self._results)

    def elapsed_ms(self, *, now: float) -> int:
        result = self.current_result
        if result is not None:
            return result.elapsed_ms
        return max(0, round((now - self.started_at) * 1_000))

    def begin_answering(self, *, now: float) -> None:
        if self.phase != "memorizing" or now < self.started_at:
            raise ValueError("翻牌完成後才能開始作答。")
        self.phase = "answering"

    def choose(self, card: str) -> None:
        if self.phase != "answering":
            raise ValueError("請先開始作答。")
        if card not in self.sequence or card in self._choices:
            raise ValueError("每張牌只能選一次。")
        self._choices.append(card)

    def undo_last(self) -> None:
        if self.phase != "answering":
            raise ValueError("作答時才能撤回。")
        if self._choices:
            self._choices.pop()

    def submit(self, *, now: float) -> LevelResult:
        return self.submit_order(self.choices, now=now)

    def submit_order(self, order: tuple[str, ...], *, now: float) -> LevelResult:
        result = self.current_result
        if result is not None:
            return result
        if self.phase != "answering" or len(order) != len(self.sequence) or set(order) != set(self.sequence):
            raise ValueError("排完這關所有的牌才能送出。")

        result = LevelResult(self.sequence, order, self.elapsed_ms(now=now))
        self._choices[:] = order
        self._results.append(result)
        self.phase = "result"
        return result

    def next_level(self, sequence: tuple[str, ...], *, now: float) -> None:
        result = self.current_result
        if result is None or not result.passed:
            raise ValueError("通過這關後才能開始下一關。")
        self._validate_sequence(sequence, len(self.sequence) + 1)
        self.sequence = sequence
        self.started_at = now
        self._choices.clear()
        self.phase = "memorizing"
