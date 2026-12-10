"""Read only the configured model identity, also when run inside a Hermes container."""
import json
import os
from pathlib import Path
import re
import sys


def plain_value(value):
    return re.split(r"\s+#", value, maxsplit=1)[0].strip().strip("'\"")


def config_route(home):
    try:
        text = (Path(home) / "config.yaml").read_text(encoding="utf-8")
        try:
            config = json.loads(text)
        except ValueError:
            try:
                import yaml
            except ImportError:
                # The macOS system Python has no PyYAML. Hermes writes block mappings.
                header = re.search(r"^model:[ \t]*([^\n]*)$", text, re.M)
                if not header:
                    return {}
                scalar = plain_value(header[1])
                if scalar and scalar[0] not in "#{[":
                    model = scalar
                else:
                    model = {}
                    for line in text[header.end():].splitlines():
                        if not line.strip() or line.lstrip().startswith("#"):
                            continue
                        if not line[0].isspace():
                            break
                        field = re.fullmatch(r"[ \t]+(default|provider):[ \t]*(.+)", line)
                        if field:
                            model[field[1]] = plain_value(field[2])
                config = {"model": model}
            else:
                try:
                    config = yaml.safe_load(text)
                except yaml.YAMLError:
                    return {}
        model = config.get("model") if isinstance(config, dict) else None
        provider = model.get("provider", "") if isinstance(model, dict) else ""
        name = model.get("default") if isinstance(model, dict) else model
        if isinstance(name, str) and name.strip():
            return {"model": name.strip(), "provider": provider if isinstance(provider, str) else ""}
    except (OSError, UnicodeError):
        pass
    return {}


def read_route(home=None, profile=""):
    base = Path(home or os.environ.get("HERMES_HOME") or "~/.hermes").expanduser()
    if profile and profile != "default":
        if not re.fullmatch(r"[\w-]+", profile):
            return {}
        base = (base.parent if base.parent.name == "profiles" else base / "profiles") / profile
    route = config_route(base)
    override = os.environ.get("HERMES_MODEL") or os.environ.get("HERMES_INFERENCE_MODEL")
    if override:
        route["model"] = override
    return route


if __name__ == "__main__":
    print(json.dumps(read_route(profile=sys.argv[1] if len(sys.argv) > 1 else "")))
