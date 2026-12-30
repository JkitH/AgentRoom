"""Someone waits for the person's answer: when to say so, and when to say it again."""

REMIND_AFTER_MS = (15 * 60_000, 4 * 60 * 60_000)


def step(asked, now):
    """0 for the question itself, one more for every reminder that is due.

    A Mac that slept through both reminders sees the last one only, so it speaks once.
    """
    return sum(now - asked >= wait for wait in REMIND_AFTER_MS)
