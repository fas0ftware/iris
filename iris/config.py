"""Settings from ~/.config/iris/config.toml (every key optional).

    [deliver]
    ntfy = "https://ntfy.sh/a-long-random-topic"   # forward here ("" = no phone)
    desktop = true                                  # notify-send on this machine

    [quiet]
    hours = "23-07"            # during these hours only messages at or above `pass` go out
    pass = "high"

    [dedup]
    minutes = 30               # the same title and text within this window is counted, not repeated

    [digest]
    at = "08:00"               # one summary of everything held back; "" = never
    weekly = "sunday"          # that day, at the same time, the week in one message; "" = never

    [topics.hestia]
    min = "default"            # below this a message is stored but never delivered
"""

from __future__ import annotations

import ipaddress
import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

PRIORITIES = ("min", "low", "default", "high", "urgent")   # ntfy's names for 1..5


class ConfigError(ValueError):
    pass


def priority(value, default: str = "default") -> str:
    """ntfy accepts 1-5 or the names (and 'max' for 5)."""
    v = str(value or "").strip().lower()
    if not v:
        return default
    if v.isdigit() and 1 <= int(v) <= 5:
        return PRIORITIES[int(v) - 1]
    if v == "max":
        return "urgent"
    return v if v in PRIORITIES else default


def rank(p: str) -> int:
    return PRIORITIES.index(p)


def valid_url(url: str) -> bool:
    u = urlparse(url)
    return u.scheme in ("http", "https") and bool(u.netloc) and len(url) <= 300 and " " not in url


RULE_ACTIONS = ("store", "hold", "always", "")


@dataclass
class Rule:
    """[[rules]] in the config: the first rule whose topic and text match decides."""
    match: str = ""          # case-insensitive text in the title or the body ("" = any)
    topic: str = ""          # "" = any topic
    action: str = ""         # store | hold | always | "" (only change the priority)
    priority: str = ""       # set this priority first ("" = keep)

    def applies(self, m: dict) -> bool:
        if self.topic and m["topic"] != self.topic:
            return False
        return not self.match or self.match.lower() in f"{m['title']}\n{m['body']}".lower()


@dataclass
class Settings:
    ntfy: str = ""
    desktop: bool = True
    quiet_start: int | None = None
    quiet_end: int | None = None
    quiet_pass: str = "high"
    dedup_minutes: float = 30
    digest_at: str = "08:00"
    topic_min: dict[str, str] = field(default_factory=dict)
    rules: list[Rule] = field(default_factory=list)
    db: Path = Path()
    host: str = "127.0.0.1"      # [server] host: "0.0.0.0" to let a phone on the home network in (needs a token)
    task_lang: str = "en"        # language of task messages: en | tr
    plan_at: str = "08:30"       # when today's plan (open tasks) goes out; "" = never
    weekly_day: str = "sunday"   # [digest] weekly: the day the week's summary goes out (at digest.at); "" = never


def token_path() -> Path:
    base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "iris" / "token"


def read_token() -> str:
    """IRIS_TOKEN, or the token file `iris pair` writes (owner-only)."""
    env = os.environ.get("IRIS_TOKEN", "").strip()
    if env:
        return env
    try:
        return token_path().read_text().strip()
    except OSError:
        return ""


def schedule_path() -> Path:
    """The daily schedule a phone app (Mentor) can take: plain text, one line per part of the day."""
    base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "iris" / "schedule.txt"


def study_path() -> Path:
    """The study plan a phone app (Mentor) can take: dated days of lessons, written by a planner script."""
    base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "iris" / "study.txt"


# How much of each file a phone takes; a longer file is refused when it is set.
TEXT_LIMITS = {"schedule": 20000, "study": 200000}


def default_path() -> Path:
    base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "iris" / "config.toml"


def state_dir() -> Path:
    base = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state")
    return base / "iris"


def _clock(at: str, name: str) -> str:
    """"HH:MM" or "" (off)."""
    if not at:
        return ""
    try:
        h, m = (int(x) for x in at.split(":"))
    except ValueError:
        raise ConfigError(f'{name} looks like "08:00"') from None
    if not (0 <= h <= 23 and 0 <= m <= 59):
        raise ConfigError(f'{name} looks like "08:00"')
    return at


def parse(raw: dict) -> Settings:
    s = Settings(db=state_dir() / "iris.db")
    d = raw.get("deliver", {})
    s.ntfy = str(d.get("ntfy", "")).strip()
    if s.ntfy and not valid_url(s.ntfy):
        raise ConfigError("deliver.ntfy must be an http(s) URL")
    s.desktop = bool(d.get("desktop", True))
    q = raw.get("quiet", {})
    hours = str(q.get("hours", "")).strip()
    if hours:
        try:
            a, b = (int(x) for x in hours.split("-"))
        except ValueError:
            raise ConfigError('quiet.hours looks like "23-07"') from None
        if not (0 <= a <= 23 and 0 <= b <= 23):
            raise ConfigError("quiet.hours must be between 0 and 23")
        s.quiet_start, s.quiet_end = a, b
    s.quiet_pass = priority(q.get("pass"), "high")
    s.dedup_minutes = float(raw.get("dedup", {}).get("minutes", 30))
    s.digest_at = _clock(str(raw.get("digest", {}).get("at", "08:00")).strip(), "digest.at")
    s.weekly_day = str(raw.get("digest", {}).get("weekly", "sunday")).strip().lower()
    if s.weekly_day not in ("", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"):
        raise ConfigError('digest.weekly must be a day of the week ("sunday") or "" (never)')
    for topic, t in (raw.get("topics") or {}).items():
        if isinstance(t, dict) and "min" in t:
            s.topic_min[str(topic)] = priority(t["min"])
    for i, r in enumerate(raw.get("rules") or []):
        if not isinstance(r, dict):
            raise ConfigError(f"rules[{i}] must be a table")
        action = str(r.get("action", "")).strip()
        if action not in RULE_ACTIONS:
            raise ConfigError(f"rules[{i}].action must be store, hold or always")
        prio = str(r.get("priority", "")).strip()
        if prio and priority(prio, "") == "":
            raise ConfigError(f"rules[{i}].priority must be one of " + ", ".join(PRIORITIES))
        rule = Rule(match=str(r.get("match", "")), topic=str(r.get("topic", "")), action=action,
                    priority=priority(prio, "") if prio else "")
        if not (rule.action or rule.priority):
            raise ConfigError(f"rules[{i}] needs an action or a priority")
        s.rules.append(rule)
    sv = raw.get("server", {})
    if not isinstance(sv, dict):
        raise ConfigError("[server] must be a table")
    s.host = str(sv.get("host", "127.0.0.1")).strip()
    try:
        ipaddress.ip_address(s.host)
    except ValueError:
        if s.host != "localhost":
            raise ConfigError("server.host must be an IP address such as 127.0.0.1 or 0.0.0.0") from None
    tk = raw.get("tasks", {})
    if not isinstance(tk, dict):
        raise ConfigError("[tasks] must be a table")
    s.task_lang = str(tk.get("lang", "en")).strip()
    if s.task_lang not in ("en", "tr"):
        raise ConfigError('tasks.lang must be "en" or "tr"')
    s.plan_at = _clock(str(tk.get("plan_at", "08:30")).strip(), "tasks.plan_at")
    if raw.get("db"):
        s.db = Path(str(raw["db"])).expanduser()
    return s


def load(path: Path | None = None) -> Settings:
    path = path or default_path()
    try:
        raw = tomllib.loads(path.read_text())
    except FileNotFoundError:
        raw = {}
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"{path}: {exc}") from None
    return parse(raw)


def in_quiet(hour: int, start: int | None, end: int | None) -> bool:
    if start is None or end is None or start == end:
        return False
    return start <= hour < end if start < end else hour >= start or hour < end
