"""可调游戏时钟：实时 / 加速 / 暂停 / 步进 / 跳转（Q15）。

tick/game_seconds 为数值权威；speed 只影响实时 runner 的墙钟 pacing，不影响确定性推进。
"""
from __future__ import annotations

SECONDS_PER_MINUTE = 60
SECONDS_PER_HOUR = 3600
SECONDS_PER_DAY = 86400


class Clock:
    """游戏时钟。

    - tick(): 推进一个 tick（暂停时 no-op）
    - step(n): 步进 n 个 tick
    - seek(tick=... / game_seconds=...): 跳转
    """

    def __init__(self, tick_duration: float = 1.0, speed: float = 1.0, days_per_year: int = 36):
        if tick_duration <= 0:
            raise ValueError("tick_duration must be > 0")
        if speed <= 0:
            raise ValueError("speed must be > 0")
        if days_per_year <= 0:
            raise ValueError("days_per_year must be > 0")
        self.tick_duration = tick_duration  # 每 tick 推进的游戏秒数
        self.speed = speed  # 墙钟倍速（实时模式 pacing 用）
        # 日历层（society-evolution §3.1）：生命周期/经济按日历日推进；tick/game_seconds 仍是数值权威（Q26 不变）。
        self.days_per_year = days_per_year  # 一游戏年多少日历日（默认 36 = 12 月 × 3 日）
        self._tick = 0
        self._game_seconds = 0.0
        self._paused = False

    @property
    def tick(self) -> int:
        return self._tick

    @property
    def game_seconds(self) -> float:
        return self._game_seconds

    @property
    def paused(self) -> bool:
        return self._paused

    @property
    def ts_game(self) -> str:
        return self.format_ts_game(self._game_seconds)

    # -- 日历层（由 game_seconds 换算，纯展示/生命周期用；数值权威仍是 game_seconds） --
    @property
    def game_days(self) -> int:
        """已过的完整日历日数（从 0 起）。"""
        return int(self._game_seconds // SECONDS_PER_DAY)

    @property
    def year(self) -> int:
        """日历年（从 1 起）。"""
        return self.game_days // self.days_per_year + 1

    @property
    def day_of_year(self) -> int:
        """年内第几天（从 1 起）。"""
        return self.game_days % self.days_per_year + 1

    @property
    def month(self) -> int:
        """日历月（从 1 起；days_per_year=36 时每月 3 日）。"""
        days_per_month = max(1, self.days_per_year // 12)
        return (self.day_of_year - 1) // days_per_month + 1

    @property
    def season(self) -> str:
        """季节（春/夏/秋/冬，按 month 每 3 月一季）。"""
        return ["春", "春", "春", "夏", "夏", "夏", "秋", "秋", "秋", "冬", "冬", "冬"][min(11, self.month - 1)]

    @property
    def date_str(self) -> str:
        """日历日期串（展示用）：Year 1-春-Month 1-Day 1。"""
        return f"Year {self.year}-{self.season}-M{self.month}-D{self.day_of_year}"

    # -- 推进 --
    def advance(self) -> None:
        """推进一个 tick（暂停时 no-op）。"""
        if self._paused:
            return
        self._tick += 1
        self._game_seconds += self.tick_duration

    def step(self, n: int = 1) -> None:
        for _ in range(n):
            self.advance()

    def advance_to(self, game_seconds: float) -> None:
        """连续推进直到 game_seconds 达标（快速推进用，O(n)，Phase 0 可接受）。"""
        while self._game_seconds < game_seconds:
            self.advance()

    # -- 控制 --
    def pause(self) -> None:
        self._paused = True

    def resume(self) -> None:
        self._paused = False

    def set_speed(self, speed: float) -> None:
        if speed <= 0:
            raise ValueError("speed must be > 0")
        self.speed = speed

    # -- 跳转 --
    def seek(self, *, tick: int | None = None, game_seconds: float | None = None) -> None:
        if tick is None and game_seconds is None:
            raise ValueError("seek requires tick= or game_seconds=")
        if tick is not None:
            if tick < 0:
                raise ValueError("tick must be >= 0")
            self._tick = tick
            self._game_seconds = tick * self.tick_duration
        else:
            if game_seconds < 0:
                raise ValueError("game_seconds must be >= 0")
            self._game_seconds = game_seconds
            self._tick = round(game_seconds / self.tick_duration)

    # -- 展示 --
    @staticmethod
    def format_ts_game(game_seconds: float) -> str:
        day = int(game_seconds // SECONDS_PER_DAY) + 1
        rem = game_seconds % SECONDS_PER_DAY
        h = int(rem // SECONDS_PER_HOUR)
        m = int((rem % SECONDS_PER_HOUR) // SECONDS_PER_MINUTE)
        s = int(rem % SECONDS_PER_MINUTE)
        return f"Day {day} {h:02d}:{m:02d}:{s:02d}"

    def __repr__(self) -> str:
        return (
            f"Clock(tick={self._tick}, game_seconds={self._game_seconds:.2f}, "
            f"paused={self._paused}, speed={self.speed})"
        )
