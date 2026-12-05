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
    min_length: int = 0
    max_length: int = 4000
    require_media: bool = False
    excluded_terms: str = ""
    tiers: str = ""

def settings_valid(s):
    if not 1 <= s.required <= 100 or not 0 <= s.remove_at < s.required:
        raise ValueError("Removal threshold must be smaller than posting threshold.")
    if not s.emoji or s.emoji == s.counter_emoji:
        raise ValueError("Vote and counter-vote emojis must differ.")
    if not 0 <= s.color <= 0xFFFFFF or not 1 <= s.max_age_hours <= 8760:
        raise ValueError("Invalid color or age.")
    if not 0 <= s.min_length <= s.max_length <= 4000:
        raise ValueError("Invalid message length range.")
    parse_tiers(s.tiers)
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

def passes_filter(settings, content, has_media):
    if not settings.min_length <= len(content) <= settings.max_length:
        return False
    if settings.require_media and not has_media:
        return False
    return not any(term.strip().casefold() in content.casefold()
                   for term in settings.excluded_terms.split(",") if term.strip())

def parse_tiers(value):
    tiers = {}
    for entry in value.split(","):
        if not entry.strip():
            continue
        try:
            count, color = entry.strip().split(":")
            count, color = int(count), int(color.lstrip("#"),16)
            if not 1 <= count <= 10000 or not 0 <= color <= 0xffffff:
                raise ValueError()
            tiers[count] = color
        except ValueError:
            raise ValueError("Use tiers like 5:#e74c3c,10:#a93226.")
    return tiers

def tier_color(settings, score):
    tiers = parse_tiers(settings.tiers)
    return tiers[max((n for n in tiers if n <= score), default=0)] if any(n <= score for n in tiers) else settings.color
