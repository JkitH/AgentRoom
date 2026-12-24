"""Classify exhausted subscriptions without turning assistant text into a handoff."""
import re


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
