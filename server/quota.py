"""Classify exhausted subscriptions without turning assistant text into a handoff."""
from datetime import datetime, timedelta
import re
from zoneinfo import ZoneInfo


# Match the entire notice. A tool failure, rate-limit warning, quote, or even a
# successful answer containing the word "quota" is not permission to change agents.
_NOTICES = {
    "gemini": re.compile(
        r"you(?: have|['’]ve) (?:exhausted your quota|reached (?:your|the) quota(?: limit)?)"
        r"(?: for this model)?(?:\. you can resume using this model at [\w ,:/()\-+]{1,100})?\.?", re.I),
    "claude": re.compile(
        r"(?:you(?: have|['’]ve) hit your (?:(?:claude|usage|session|weekly|5-hour) )?limit|"
        r"claude (?:ai )?usage limit reached)(?:\s*[·∙|]\s*resets [\w ,:/()\-+]{1,100})?\.?", re.I),
    "codex": re.compile(
        r"you(?: have|['’]ve) hit your usage limit(?:\. try again at [\w ,:/()\-+]{1,100})?\.?", re.I),
    "hermes": re.compile(
        r"you exceeded your current quota, please check your plan and billing details\.?", re.I),
}
_CODES = {"usage_limit_exceeded", "usage_limit_reached", "insufficient_quota", "model_quota_exhausted",
          "quota_exhausted", "quota_limit_exceeded", "quota_exceeded"}
_SHORT = re.compile(r"(?:usage limit (?:reached|exceeded)|(?:model |account )?quota (?:exhausted|depleted)|"
                    r"(?:本月|本週|今日)?(?:使用)?額度已(?:用完|耗盡))[.。]?", re.I)


def _notice(agent, text):
    return bool(agent in _NOTICES and isinstance(text, str) and len(text) <= 512
                and len(text.strip().splitlines()) == 1 and _NOTICES[agent].fullmatch(text.strip()))


def is_limit(agent, error, *, nested=False):
    """Classify only provider errors from a validated terminal event."""
    if isinstance(error, dict):
        # An explicit Codex reason outranks the prose. In particular
        # sessionBudgetExceeded, rateLimitExceeded and spend caps are distinct.
        if error.get("codexErrorInfo") is not None:
            return agent == "codex" and error["codexErrorInfo"] == "usageLimitExceeded"
        code = error.get("code")
        if isinstance(code, int) and code in (401, 403, -32000, -32002, -32601, -32602):
            return False
        tags = {v.lower() for v in (code, error.get("type"), error.get("reason")) if isinstance(v, str)}
        if tags.intersection({"rate_limit_exceeded", "rate_limit_error", "authentication_error", "unauthorized",
                              "context_length_exceeded", "billing_error"}):
            return False
        if tags.intersection(_CODES):
            return True
        # JSON-RPC may put a provider's error in data under a generic -32603.
        if not nested and isinstance(error.get("data"), (str, dict)):
            return is_limit(agent, error["data"], nested=True)
        error = error.get("message")
    return bool(isinstance(error, str) and (error.strip().lower() in _CODES
                or _SHORT.fullmatch(error.strip()) or _notice(agent, error)))


def exhausted(agent, acc):
    """Only an explicit provider failure can trigger a pre-authorized fallback."""
    if agent not in _NOTICES or acc.completed or not acc.error:
        return False
    return getattr(acc, "quota_error", None) == (agent, acc.error)


def is_rate_limit(error, *, nested=False):
    """Rate limits can pause work but must never authorize an automatic handoff."""
    if isinstance(error, dict):
        if error.get("codexErrorInfo") is not None:
            return error["codexErrorInfo"] == "rateLimitExceeded"
        if error.get("code") == 429 or any(str(error.get(k, "")).lower() in
                ("rate_limit_exceeded", "rate_limit_error", "too_many_requests", "429")
                for k in ("code", "type", "reason")):
            return True
        if not nested and is_rate_limit(error.get("data"), nested=True):
            return True
        error = error.get("message")
    return isinstance(error, str) and bool(re.match(
        r"^(?:HTTP\s+)?(?:429\b|rate[ _-]limit(?:[ _-](?:exceeded|reached|error))?\b|too many requests\b)",
        error.strip(), re.I))


def throttled(agent, acc):
    return bool(not acc.completed and acc.error and getattr(acc, "rate_error", None) == (agent, acc.error))


def suspected(agent, acc):
    """Some CLIs end normally with a stock notice. Pause for input, never auto-switch."""
    if not acc.completed or acc.error:
        return False
    return _notice(agent, acc.final if acc.final is not None else acc.text)


# ---------------------------------------------------------------- when the quota comes back

_FAR = timedelta(days=35)      # no subscription window is longer than a month
_JUST = timedelta(minutes=10)  # "resets 3pm", read at 3:01, is today and not tomorrow
_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_WHEN = re.compile(r"\b(?:resets(?: at)?|try again at|using this model at)\s+(?P<when>[^·|]+)$", re.I)
_CLOCK = re.compile(
    r"(?:(?P<month>[a-z]{3,9})\.? (?P<day>\d{1,2})(?:st|nd|rd|th)?(?:,? (?P<year>20\d\d))?(?:,| at)? )?"
    r"(?P<hour>\d{1,2})(?::(?P<minute>\d{2}))?(?::\d{2})? ?(?P<half>[ap]m)?(?: \((?P<zone>[\w/+\-]+)\))?", re.I)


def _seconds(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return value / 1000 if value > 1e11 else value


def claude_reset(info):
    """The time in Claude Code's own rate-limit event, once a request was really refused."""
    if isinstance(info, dict) and info.get("status") == "rejected":
        return _seconds(info.get("resetsAt"))
    return None


def codex_reset(limits):
    """The app server lists every window. Work can go on once all the used-up ones have reset."""
    if not isinstance(limits, dict):
        return None
    windows = [w for w in (limits.get("primary"), limits.get("secondary")) if isinstance(w, dict)]
    full = [_seconds(w.get("resetsAt")) for w in windows
            if isinstance(w.get("usedPercent"), (int, float)) and w["usedPercent"] >= 100]
    return max(full) if full and None not in full else None


def _written(text, now):
    """The time a stock notice gives. Anything it does not say plainly is None: nobody guesses for the person."""
    found = _WHEN.search(text.strip().rstrip("."))
    clock = found and _CLOCK.fullmatch(" ".join(found["when"].split()))
    if not clock:
        return None
    hour, minute, half = int(clock["hour"]), int(clock["minute"] or 0), (clock["half"] or "").lower()
    if half and not 1 <= hour <= 12 or not half and clock["minute"] is None:
        return None
    if half:
        hour = hour % 12 + (12 if half == "pm" else 0)
    try:
        # Without a zone the notice means this computer's clock.
        here = datetime.fromtimestamp(now, ZoneInfo(clock["zone"])) if clock["zone"] else datetime.fromtimestamp(now)
        at = here.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if clock["month"]:
            month = _MONTHS.index(clock["month"][:3].lower()) + 1
            at = at.replace(year=int(clock["year"] or here.year), month=month, day=int(clock["day"]))
            if not clock["year"] and at < here - _FAR:
                at = at.replace(year=at.year + 1)
        elif at < here - _JUST:
            at += timedelta(days=1)
        return at.timestamp()
    except (ValueError, KeyError, OSError):
        return None


def stated_reset(error, now):
    """The time inside a refused request's own words, wherever its provider put them."""
    for _ in range(3):
        if isinstance(error, dict):
            at = stated_reset(error.get("message"), now)
            if at is not None:
                return at
            error = error.get("data")
    return _written(error, now) if isinstance(error, str) else None


def resets_at(agent, acc, now):
    """Seconds since 1970 when this agent can work again, or None when its provider did not say."""
    at = getattr(acc, "resets_at", None)
    if at is None:
        said = acc.final if acc.final is not None else acc.text
        at = _written(said, now) if _notice(agent, said) else None
    if at is None or not now - _JUST.total_seconds() <= at <= now + _FAR.total_seconds():
        return None
    return at
