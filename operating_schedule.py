"""Daily local-time operating policy shared by launchers and watchdog."""
from datetime import datetime


def is_operating_time(current=None):
    current = current or datetime.now()
    return 6 <= current.hour < 17


if __name__ == "__main__":
    raise SystemExit(0 if is_operating_time() else 1)
