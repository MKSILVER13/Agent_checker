from __future__ import annotations

from datetime import date, timedelta


class LocalDateOptionAgent:
    """Suggests distinct future weekdays; it does not check real calendar availability."""

    def get_three_options(self, excluded_dates: set[str], today: date | None = None) -> list[str]:
        base = today or date.today()
        options: list[str] = []
        for offset in range(1, 366):
            candidate = base + timedelta(days=offset)
            value = candidate.isoformat()
            if candidate.weekday() < 5 and value not in excluded_dates:
                options.append(value)
                if len(options) == 3:
                    return options
        return options
