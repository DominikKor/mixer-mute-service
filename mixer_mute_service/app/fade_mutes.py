"""Music that fades out is muted on the mixer only after the fade.

Background music (e.g. Missionsgaben) fades out when the program moves on
(app/profile_stops.py). The next row's mute group unmutes at once, and its
exclusive unmute mutes every other channel, also the one the music comes in
on: the music broke off instead of fading. An audio Desktop key can name its
mixer channel(s) ("mixer_channels", set by hand in the profile editor, never
guessed). When a row starts while such music is stopped with a fade:

- the row's group is set at once as before (its own channels all or
  nothing, the other channels muted at once), only the mute of the music's
  channels is held (Controller.group_set ``hold``);
- after the fade plus FADE_MARGIN_SECONDS the controller mutes them through
  its normal path and checks (fader, mute and solo known on this
  connection), unless a newer command for the channel replaced the held
  mute, panic cancelled it, the connection was renewed, or the channel is
  already muted. Every outcome is logged ("HELD"). A held mute never waits
  longer than MAX_HOLD_SECONDS;
- a newer row while it is still held keeps it held (to the same time) when
  that row's group mutes the channel too, and drops it when its group
  unmutes the channel;
- a stop key (the audio key's own stop, a step's stop key) of music with a
  fade lets a mute still held for its channels wait for that fade.

Without mixer_channels nothing changes: the channels are muted with the
group at once, as before.
"""

from __future__ import annotations

import logging
from typing import Iterable, Optional

from .row_files import profile_of_start

log = logging.getLogger("mixer.fade_mutes")

# The agent starts the fade when the stop arrives (a few ms after the group).
FADE_MARGIN_SECONDS = 1.5


def _fading_profile(state, start: str):
    """The audio profile a program start fades out with, if it names its
    mixer channels; else None."""
    profiles = state.cfg.desktop_display.profiles
    profile = profiles.get(start) or profiles.get(profile_of_start(start) or "")
    if profile is None or profile.kind != "audio" or not profile.fade or not profile.mixer_channels:
        return None
    return profile


def hold_for(state, stops: Iterable[tuple]) -> dict:
    """{channel: seconds} to hold for these stops [(start id, kind)]."""
    hold: dict = {}
    for start, kind in stops:
        if kind != "audio":
            continue
        profile = _fading_profile(state, start)
        if profile is None:
            continue
        for channel in profile.mixer_channels:
            hold[channel] = max(hold.get(channel, 0.0), profile.fade_seconds + FADE_MARGIN_SECONDS)
    return hold


def hold_for_row(state, row: dict) -> dict:
    """{channel: seconds}: the music earlier rows started that this row's
    start fades out (what stop_previous will stop), by its mixer channels."""
    from .profile_stops import to_stop  # profile_stops imports this module
    return hold_for(state, ((start, kind) for start, (_ip, kind) in to_stop(state, row).items()))


def stopping(state, stops: Iterable[tuple]) -> None:
    """A fade-out starts now for these stops: mutes still held for their
    channels wait until it is over."""
    controller = getattr(state, "controller", None)
    if controller is None:
        return
    for channel, seconds in hold_for(state, stops).items():
        controller.extend_held([channel], seconds)


def stopping_profile(state, profile_id: str) -> None:
    """The audio key's own stop (app/actions.py control_audio)."""
    stopping(state, [(profile_id, "audio")])


def held(state) -> Optional[dict]:
    controller = getattr(state, "controller", None)
    return controller.held_mutes() if controller is not None else None
