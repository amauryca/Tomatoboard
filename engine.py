"""Pure configuration and vote logic."""
from dataclasses import dataclass, replace
import re

@dataclass(frozen=True)
class Settings:
    destination: int
    required: int = 3
    remove_at: int = 1
    emoji: str = "🍅"
    counter_emoji: str = ""
    color: int = 0xE74C3C
    enabled: bool = True
    mirror_votes: bool = True
    max_age_hours: int = 168
    media: bool = True

def settings_valid(s):
    if not 1 <= s.required <= 100 or not 0 <= s.remove_at < s.required:
        raise ValueError("Removal threshold must be smaller than posting threshold.")
    if not s.emoji or s.emoji == s.counter_emoji:
        raise ValueError("Vote and counter-vote emojis must differ.")
    if not 0 <= s.color <= 0xFFFFFF or not 1 <= s.max_age_hours <= 8760:
        raise ValueError("Invalid color or age.")
    return s

def effective(base, overrides):
    for patch in overrides:
        base = replace(base, **patch)
    return settings_valid(base)

def vote_score(positive, negative, author):
    return max(0, len(set(positive) - set(negative) - {author}) -
               len(set(negative) - {author}))

def should_post(score, existing, settings, locked=False):
    return settings.enabled and (locked and existing or
        score > settings.remove_at if existing else score >= settings.required)

def parse_message(value, guild):
    value = value.strip()
    match = re.fullmatch(r"https://(?:www\.|canary\.|ptb\.)?discord(?:app)?\.com/channels/(\d+)/(\d+)/(\d+)/?", value)
    if not match or int(match[1]) != guild:
        raise ValueError("Use a message link from this server.")
    return int(match[2]), int(match[3])
