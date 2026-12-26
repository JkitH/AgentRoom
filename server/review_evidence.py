"""Extract test evidence without retaining command arguments or console output."""
import re


def test_runner(command):
    """Recognize a single test invocation. Never credit prose, shell chains or discovery-only flags."""
    if not isinstance(command, str):
        return None
    wrapper = re.fullmatch(r"""(?:/bin/)?(?:ba|z)?sh -l?c (['"])([^'"]+)\1""", command)
    if wrapper:
        command = wrapper[2]
    if command.strip() in ("npm test", "npm run test"):
        return command.strip()
    # Deliberately narrow. Paths and common verbosity flags only. Retain the runner, not its arguments.
    match = re.fullmatch(r"((?:python3? -m )?pytest|python3? -m unittest|go test|cargo test|swift test)"
                         r"(?: +(?:-[qv]+|[a-zA-Z0-9_./][a-zA-Z0-9_.:/-]*))*", command.strip())
    return match[1] if match else None


def passed_count(runner, output):
    """Use runner-specific summaries only. A successful command alone has no test count."""
    if not runner or not isinstance(output, str):
        return None
    tail = re.sub(r"\x1b\[[0-9;]*m", "", output[-16384:]).strip()
    num = r"([1-9]\d{0,8})"
    if runner.endswith("pytest"):
        pattern = r"^=*[ ]*" + num + r" passed(?:, \d+ (?:skipped|xfailed|deselected|warnings?))* in [\d.]+s(?: \([\d:]+\))?[ =]*$"
    elif runner.endswith("unittest"):
        pattern = r"^Ran " + num + r" tests? in [\d.]+s\s+OK$"
    elif runner == "cargo test":
        pattern = r"^test result: ok\. " + num + r" passed; 0 failed;"
    elif runner == "swift test":
        pattern = r"^✔ Test run with " + num + r" tests?(?: in \d+ suites?)? passed after [\d.]+ seconds?\."
    elif runner.startswith("npm "):
        pattern = r"^(?:Tests?:\s+|Tests\s+)" + num + r" passed(?:, \d+ total| \(\d+\))?$"
    elif runner == "go test" and re.search(r"^ok\s+", tail, re.M):
        return len(re.findall(r"^--- PASS: Test\w+ \([\d.]+s\)$", tail, re.M)) or None
    else:
        return None
    counts = re.findall(pattern, tail, re.M)
    # Never inflate a total by adding repeated suites or retries together.
    return int(counts[0]) if len(counts) == 1 else None
