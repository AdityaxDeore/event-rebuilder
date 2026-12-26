from dataclasses import dataclass, field


@dataclass(frozen=True)
class SoundEvent:
    t: float
    label: str


@dataclass(frozen=True)
class Segment:
    start: float
    end: float
    text: str
    claims: dict = field(default_factory=dict)


@dataclass
class Clip:
    clip_id: str
    filename: str
    device: str
    duration: float
    recorded_at: str = ""
    sound_events: list = field(default_factory=list)
    segments: list = field(default_factory=list)
