"""Which character stands for which agent. Every character belongs to one agent at a time."""
from agent_capabilities import ORDER

# The first four are the built-in agents' own; the rest are spare.
SPARE = ("echo", "spark", "atlas", "cosmo", "iris", "zephyr")
FACES = (*ORDER, *SPARE)


def resolve(agents, saved):
    """{agent: character}. Saved choices win, then each agent's own character, then the first free one.
    An agent gets "" only when all characters are taken."""
    saved = saved if isinstance(saved, dict) else {}
    out, used = {}, set()
    for wanted in (saved.get, lambda a: a):
        for a in agents:
            face = wanted(a)
            if a not in out and isinstance(face, str) and face in FACES and face not in used:
                out[a] = face
                used.add(face)
    free = [f for f in (*SPARE, *ORDER) if f not in used]
    for a in agents:
        if a not in out:
            out[a] = free.pop(0) if free else ""
    return out


def assign(agents, saved, changes):
    """The new saved map, or ValueError when a character is unknown or already taken."""
    if not isinstance(changes, dict) or not changes:
        raise ValueError("角色設定格式錯誤")
    faces = resolve(agents, saved)
    for a, face in changes.items():
        if a not in faces:
            raise ValueError("找不到這位夥伴，請重新整理後再選角色")
        if face not in FACES:
            raise ValueError("沒有這個角色")
        faces[a] = face
    chosen = [f for f in faces.values() if f]
    if len(set(chosen)) != len(chosen):
        raise ValueError("這個角色已經有夥伴在用，請選另一個")
    return {**(saved if isinstance(saved, dict) else {}), **{a: f for a, f in faces.items() if f}}
