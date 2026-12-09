"""Orchestration: tie state + safety + protocol + client together.

Every public method here is the *only* sanctioned way to cause bytes to reach
the mixer. There is deliberately no path that sends without first passing the
safety layer, and no unsafe debug switch.

Single-channel commands run under one command lock: reading the state, the
safety check, building, sending and recording the result are one step, so two
concurrent requests (a Stream Deck mute and a UI fader drag) can never both act
on the same old state and leave the mixer and the store disagreeing.

Group commands additionally run under one group lock (taken before, and never
inside, the command lock): the toggle decision, the group's sends and the
exclusive unmute (muting every other channel) are one step, so two group
buttons pressed at once run one after the other instead of interleaving.

The sending flag (panic) is persisted, so a service restart during a show
keeps sending disabled until someone enables it again.

All results are plain JSON-compatible dicts matching the briefing's examples.
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .buses import main_output_channels
from .channel_preferences import ChannelPreferences
from .config import Config
from .groups import GroupError, GroupStore
from .jsonstore import CorruptJSONError, read_json, write_json_atomic
from .link import MixerLink
from .protocol import (
    build_bus_command,
    build_mute_command,
    fader_hex_to_value,
    fader_value_to_hex,
)
from .safety import SafetyResult, check_channel_mute_state, check_channel_send
from .state import ChannelState, StateStore

log = logging.getLogger("mixer.controller")

# A mute held for a fade-out never waits longer than this (the longest fade
# is 30 s): whatever happens, the timer runs out and the mute is sent (or
# logged as not sendable).
MAX_HOLD_SECONDS = 35.0
# A held mute that could not be sent when due (a stale link, a failed send)
# is tried once more, only while the channel is still exactly as observed
# when the mute was held: same connection, same fader, mute and solo, no
# change seen in between (StateStore.change_count) and no newer command; and
# only within this time. Panic, a reconnect or any change at the console
# cancels the retry for good. The page warns that the channel may be open
# until it is seen muted or a newer command for it was sent.
RETRY_WINDOW_SECONDS = 120.0
RETRY_POLL_SECONDS = 1.0
# A hold asked for again with (about) the same end keeps its timer.
HOLD_SAME_SECONDS = 0.1


@dataclass
class HeldMute:
    """A mute an unmuted group would have sent at once, held while the
    channel's music fades out (app/fade_mutes.py)."""
    due: float                 # time.monotonic() when it is sent
    epoch: float               # the connection it was decided on
    generation: int            # the channel's command count when it was decided
    group: str = ""
    # The channel as observed when the mute was held: (fader_hex, muted,
    # solo), None if not fully known then (no retry); and the store's change
    # count for it then.
    seen: Optional[tuple] = None
    changes: int = -1
    token: str = field(default_factory=lambda: uuid.uuid4().hex)
    task: Optional[asyncio.Task] = None


@dataclass
class OpenAfterHold:
    """A held mute that was cancelled or not sent: the channel may still be
    open. Shown on the page with a "mute now" key until the channel is seen
    muted or a newer command for it was sent."""
    kind: str                  # "cancelled" (panic) or "failed" (not sent when due)
    reason: str
    since: float               # time.monotonic()
    generation: int            # the channel's command count then
    not_before: float = 0.0    # time.monotonic(): never before the fade was over
    epoch: float = 0.0         # the connection the hold was decided on
    seen: Optional[tuple] = None   # the channel then (HeldMute.seen)
    changes: int = -1          # the store's change count then
    # waiting | failed | newer command | changed | panic | reconnect | expired | off
    retry: str = "waiting"
    token: str = field(default_factory=lambda: uuid.uuid4().hex)
    task: Optional[asyncio.Task] = None


class Controller:
    def __init__(
        self, cfg: Config, store: StateStore, client: MixerLink,
        groups: GroupStore, channel_preferences: Optional[ChannelPreferences] = None,
        *, panic_path: Optional[Path] = None,
    ) -> None:
        self._cfg = cfg
        self._store = store
        self._client = client
        self._groups = groups
        self._channel_preferences = channel_preferences
        self._command_lock = asyncio.Lock()
        self._group_lock = asyncio.Lock()
        self._panic_path = panic_path
        self._enabled = self._load_enabled()
        self._held: Dict[int, HeldMute] = {}
        self._open: Dict[int, OpenAfterHold] = {}
        # Per channel: how many mute/unmute commands were decided for it. A
        # held mute or its retry only goes out if no newer one came.
        self._generation: Dict[int, int] = {}

    # -- panic (sending on/off) ----------------------------------------------

    def _load_enabled(self) -> bool:
        if self._panic_path is None:
            return True
        try:
            data = read_json(self._panic_path, dict)
        except FileNotFoundError:
            return True
        except CorruptJSONError:
            log.error("panic state %s unreadable: sending stays DISABLED until enabled again",
                      self._panic_path)
            return False
        enabled = data.get("enabled")
        if not isinstance(enabled, bool):
            log.error("panic state %s has no valid 'enabled': sending stays DISABLED until "
                      "enabled again", self._panic_path)
            return False
        if not enabled:
            log.warning("sending is DISABLED (panic was active before the restart)")
        return enabled

    @property
    def enabled(self) -> bool:
        return self._enabled

    @enabled.setter
    def enabled(self, value: bool) -> None:
        value = bool(value)
        if value != self._enabled:
            log.warning("PANIC sending %s", "ENABLED" if value else "DISABLED")
        self._enabled = value
        if not value:
            self.cancel_held(reason="panic")
        if self._panic_path is not None:
            try:
                write_json_atomic(self._panic_path, {"enabled": value})
            except OSError as exc:
                # The switch itself still takes effect in memory.
                log.error("could not save panic state to %s: %s", self._panic_path, exc)

    async def always_on_channels(self) -> set:
        if self._channel_preferences is None:
            return set()
        return await self._channel_preferences.list_always_on()

    async def set_channel_always_on(self, channel: int, enabled: bool) -> dict:
        if channel not in self._cfg.valid_channels():
            return {"ok": False, "channel": channel, "reason": "invalid channel"}
        if self._channel_preferences is None:
            return {"ok": False, "channel": channel, "reason": "channel preferences unavailable"}
        await self._channel_preferences.set_always_on(channel, enabled)
        return {"ok": True, "channel": channel, "always_on": enabled}

    # -- global gate -------------------------------------------------------

    def _global_block_reason(self) -> Optional[str]:
        if not self._enabled:
            return "service disabled (panic)"
        if not self._client.connected:
            return "no mixer connection"
        if self._client.link_stale():
            return "no data from mixer (link stale)"
        return None

    def global_block_reason(self) -> Optional[str]:
        """Why nothing at all is sent right now (panic, no connection, stale
        link), or None. For the page's locked banner."""
        return self._global_block_reason()

    def send_block_reason(self, channel: int, cs: Optional[ChannelState]) -> Optional[str]:
        """Why a toggle or fader move of this channel would be refused right
        now (None: it would be sent). The same checks as the send path (panic,
        connection, stale link, fader, solo and mute state of the current
        link), so the page can say why a strip is locked."""
        reason = self._global_block_reason()
        if reason is not None:
            return reason
        safety = check_channel_send(
            channel, cs, self._cfg, session_epoch=self._client.session_epoch,
            require_mute_state=True,
        )
        return None if safety.ok else safety.reason

    def is_send_safe(self, channel: int, cs: Optional[ChannelState]) -> bool:
        """Would a mute/unmute of this channel be sent right now? The same
        checks as the send path (panic, connection, stale link, channel
        state), for the UI's "safe" flag."""
        if self._global_block_reason() is not None:
            return False
        return check_channel_send(
            channel, cs, self._cfg, session_epoch=self._client.session_epoch
        ).ok

    # -- single channel ----------------------------------------------------

    def _bus(self, channel: int):
        return next((b for b in self._cfg.mixer.buses if b.channel == channel), None)

    @staticmethod
    def _blocked(channel: int, action: str, reason: str,
                 safety: Optional[SafetyResult] = None) -> dict:
        age = safety.age_seconds if safety is not None else None
        log.warning(
            "BLOCKED channel=%s action=%s reason=%r%s",
            channel, action, reason, "" if age is None else f" age={age:.2f}s",
        )
        result = {"ok": False, "channel": channel, "reason": reason}
        if age is not None:
            result["age_seconds"] = round(age, 3)
        return result

    async def _checked_state(
        self, channel: int, action: str, *, require_mute_state: bool
    ) -> Tuple[Optional[ChannelState], Optional[dict]]:
        """(state, None) if the channel may be sent to, else (None, blocked result)."""
        reason = self._global_block_reason()
        if reason:
            return None, self._blocked(channel, action, reason)
        cs = await self._store.get_channel(channel)
        safety = check_channel_send(
            channel, cs, self._cfg,
            session_epoch=self._client.session_epoch,
            require_mute_state=require_mute_state,
        )
        if not safety.ok:
            return None, self._blocked(channel, action, safety.reason, safety)
        return cs, None

    async def _send(
        self, channel: int, muted: bool, fader_hex: str, action: str, *, solo: bool
    ) -> Tuple[Optional[str], Optional[dict]]:
        """Build and send one command -> (sent_hex, None) or (None, error result).

        ``solo`` is required: every command also writes the console's solo
        flag, so the caller must pass the observed one."""
        try:
            bus = self._bus(channel)
            if bus is not None:
                payload = build_bus_command(bus.id, muted, fader_hex, solo=solo)
            else:
                payload = build_mute_command(
                    channel, muted, fader_hex, self._cfg.mixer.max_channels, solo=solo
                )
        except ValueError as exc:
            return None, self._blocked(channel, action, str(exc))
        try:
            await self._client.send(payload)
        except Exception as exc:  # noqa: BLE001
            log.error("FAILED channel=%s action=%s error=%r", channel, action, str(exc))
            return None, {"ok": False, "channel": channel, "reason": f"send failed: {exc}"}
        return payload.hex(), None

    async def channel_set(self, channel: int, target_muted: bool) -> dict:
        if channel not in self._cfg.valid_channels():
            return self._blocked(channel, _act(target_muted), "invalid channel")
        async with self._command_lock:
            return await self._channel_set_locked(channel, target_muted)

    async def _channel_set_locked(self, channel: int, target_muted: bool) -> dict:
        # A newer mute or unmute of this channel replaces a held one (and
        # stops a retry of one that was not sent).
        self._generation[channel] = self._generation.get(channel, 0) + 1
        self._drop_held(channel, "a newer command for the channel")
        action = _act(target_muted)
        cs, blocked = await self._checked_state(channel, action, require_mute_state=False)
        if blocked:
            return blocked
        assert cs is not None and cs.fader_hex is not None
        fader_hex = cs.fader_hex
        # The console's solo is sent back as observed, never changed by us
        # (the safety check guarantees it is known).
        solo = bool(cs.solo)
        sent_hex, error = await self._send(channel, target_muted, fader_hex, action, solo=solo)
        if error:
            return error

        # The mixer does not echo our injected command back, so record the new
        # mute state ourselves -- otherwise toggle would never see it change.
        await self._store.set_muted(channel, target_muted)
        self._drop_open(channel, "muted" if target_muted else "opened again by a newer command")

        log.info(
            "SENT channel=%s action=%s fader=%s solo=%s payload=%s",
            channel, action, fader_hex, solo, sent_hex,
        )
        return {
            "ok": True,
            "channel": channel,
            "target_muted": target_muted,
            "fader_hex": fader_hex,
            "sent_hex": sent_hex,
        }

    async def channel_set_fader(self, channel: int, value: float, *, only_muted: bool = False) -> dict:
        """Move a channel's fader to ``value`` (0..1000, 0 = -inf).

        The mixer has no fader-only command: every command also writes the mute
        flag. So the channel's mute state must be known from an observed frame,
        and it is sent back unchanged -- an unknown mute state blocks the move
        instead of guessing (guessing "unmuted" could open a muted channel).

        ``only_muted`` (a program row's stored faders): moved only if the
        channel is observed muted at sending, under the command lock; an open
        channel (e.g. unmuted by hand a moment ago) is left as it is.
        """
        if channel not in self._cfg.valid_channels():
            return self._blocked(channel, "fader", "invalid channel")

        try:
            fader_hex = fader_value_to_hex(value)
        except ValueError:
            log.warning("BLOCKED channel=%s action=fader reason='invalid fader value' value=%r", channel, value)
            return {"ok": False, "channel": channel, "reason": "invalid fader value"}

        async with self._command_lock:
            cs, blocked = await self._checked_state(channel, "fader", require_mute_state=True)
            if blocked:
                return blocked
            assert cs is not None and cs.muted is not None
            muted = cs.muted
            if only_muted and muted is not True:
                log.info("channel=%s action=fader not moved: open (only muted channels are set)", channel)
                return {"ok": True, "channel": channel, "skipped": "open"}
            solo = bool(cs.solo)
            sent_hex, error = await self._send(channel, muted, fader_hex, "fader", solo=solo)
            if error:
                return error
            await self._store.set_fader(channel, fader_hex)

        log.info(
            "SENT channel=%s action=fader value=%.2f muted=%s solo=%s fader=%s payload=%s",
            channel, fader_hex_to_value(fader_hex), muted, solo, fader_hex, sent_hex,
        )
        return {
            "ok": True,
            "channel": channel,
            "fader_value": fader_hex_to_value(fader_hex),
            "fader_hex": fader_hex,
            "muted": muted,
            "sent_hex": sent_hex,
        }

    async def channel_recall_fader(self, channel: int, fader_hex: str, *, only_muted: bool = False) -> dict:
        """Recall a stored fader_hex (e.g. a saved preset). Same safety as
        channel_set_fader: the value must be a real fader position and the
        current mute state is preserved, never guessed."""
        value = fader_hex_to_value(fader_hex)
        if value is None:
            log.warning("BLOCKED channel=%s action=recall-fader reason='invalid fader_hex' hex=%r",
                        channel, fader_hex)
            return {"ok": False, "channel": channel, "reason": "invalid fader_hex"}
        return await self.channel_set_fader(channel, value, only_muted=only_muted)

    async def channel_toggle(self, channel: int) -> dict:
        if channel not in self._cfg.valid_channels():
            return self._blocked(channel, "toggle", "invalid channel")
        async with self._command_lock:
            # Decide and send under the same lock, so the decision cannot be
            # based on a state another request is just changing.
            cs, blocked = await self._checked_state(channel, "toggle", require_mute_state=True)
            if blocked:
                return blocked
            assert cs is not None and cs.muted is not None
            return await self._channel_set_locked(channel, not cs.muted)

    # -- groups ------------------------------------------------------------

    async def _group_channels(self, group: str) -> Optional[List[int]]:
        return await self._groups.get(group)

    async def _evaluate_group(
        self, channels: List[int], *, require_mute_state: bool
    ) -> Tuple[List[dict], dict]:
        """Return (unsafe_details, {channel: ChannelState}) for the group."""
        details: List[dict] = []
        states = {}
        for ch in channels:
            cs = await self._store.get_channel(ch)
            states[ch] = cs
            safety = check_channel_send(
                ch, cs, self._cfg,
                session_epoch=self._client.session_epoch,
                require_mute_state=require_mute_state,
            )
            if not safety.ok:
                details.append(safety.as_detail(ch))
        return details, states

    def _group_blocked(self, group: str, action: str, reason: str, **extra) -> dict:
        log.warning("BLOCKED group=%s action=%s reason=%r%s", group, action, reason,
                    "".join(f" {k}={v}" for k, v in extra.items()))
        return {"ok": False, "group": group, "reason": reason, **extra}

    async def group_set(self, group: str, target_muted: bool,
                        hold: Optional[Dict[int, float]] = None) -> dict:
        """``hold`` (a program row, app/fade_mutes.py): {channel: seconds} of
        channels whose music is fading out. Their mute by the exclusive
        unmute is held that long instead of sent at once; mutes still held
        from an earlier row keep their time. Without it (a group key, the
        API) every mute goes out at once and replaces a held one."""
        async with self._group_lock:
            channels = await self._group_channels(group)
            if channels is None:
                return self._group_blocked(group, _act(target_muted), "unknown group")
            reason = self._global_block_reason()
            if reason:
                return self._group_blocked(group, _act(target_muted), reason)
            return await self._group_set_locked(group, channels, target_muted, hold=hold)

    async def _group_set_locked(self, group: str, channels: List[int], target_muted: bool,
                                hold: Optional[Dict[int, float]] = None) -> dict:
        always_on = await self.always_on_channels()
        main = main_output_channels(self._cfg)
        # Groups never switch the main L/R output, in either direction; always-on
        # channels are only kept from being muted.
        protected = sorted(set(channels) & ((always_on if target_muted else set()) | main))
        action_channels = [ch for ch in channels if ch not in protected]
        if not action_channels:
            return {
                "ok": True, "group": group, "target_muted": target_muted,
                "results": [], "skipped": [], "protected": protected,
            }

        unsafe, _ = await self._evaluate_group(action_channels, require_mute_state=False)
        if unsafe and not self._cfg.safety.allow_partial_groups:
            log.warning("BLOCKED group=%s action=%s reason=unsafe details=%s",
                        group, _act(target_muted), unsafe)
            return {
                "ok": False,
                "group": group,
                "reason": "unsafe group operation",
                "details": unsafe,
            }

        unsafe_channels = {d["channel"] for d in unsafe}
        results = []
        delay = self._cfg.safety.group_send_delay_ms / 1000.0
        sent_any = False
        for ch in action_channels:
            if ch in unsafe_channels:
                # only reachable when allow_partial_groups is explicitly enabled
                continue
            if sent_any:
                await asyncio.sleep(delay)
            results.append(await self.channel_set(ch, target_muted))
            sent_any = True

        # The group is complete only if every member was sent successfully:
        # none skipped as unsafe (partial mode), none failed, and at least one
        # sent (all([]) would be True for a group whose members were all
        # skipped).
        group_complete = (
            bool(results) and not unsafe_channels and all(r.get("ok") for r in results)
        )

        # Exclusive unmute: unmuting a group also mutes every OTHER channel
        # (incl. buses), but muting a group leaves the others alone. Channels we
        # can't safely mute (no current fader) are skipped, not forced. Only
        # after the group itself came up completely: muting everything else
        # around a group that stayed (partly) muted could silence the whole room.
        others = []
        protected_others = []
        others_skipped_reason = None
        held_now: Dict[int, float] = {}
        if not target_muted and self._cfg.safety.exclusive_group_unmute and group_complete:
            if self._channel_preferences is not None and not self._channel_preferences.readable:
                # Which channels are "always on" is unknown: muting the others
                # could silence a protected channel (e.g. the presenter mic).
                others_skipped_reason = "always-on channels unknown (preferences file unreadable)"
                log.error("group=%s action=unmute: other channels NOT muted: %s",
                          group, others_skipped_reason)
            else:
                members = set(channels)
                other_channels = self._cfg.valid_channels() - members
                # never the main L/R output: that would silence the whole room
                keep = always_on | main
                protected_others = sorted(other_channels & keep)
                fading = self._hold_seconds(hold)
                for ch in sorted(other_channels - keep):
                    cs = await self._store.get_channel(ch)
                    if cs is not None and cs.muted is True:
                        self._drop_held(ch, "already muted")
                        continue  # already muted, nothing to do
                    if ch in fading:
                        # Its music fades out: muted when the fade is over.
                        held_now[ch] = self._hold(ch, fading[ch], group, cs)
                        continue
                    await asyncio.sleep(delay)
                    others.append(await self.channel_set(ch, True))

        out = {
            "ok": group_complete,
            "group": group,
            "target_muted": target_muted,
            "results": results,
            "skipped": sorted(unsafe_channels) if unsafe_channels else [],
        }
        if protected:
            out["protected"] = protected
        if protected_others:
            out["protected_others"] = protected_others
        if held_now:
            out["held_mutes"] = held_now
        if others_skipped_reason:
            out["others_skipped_reason"] = others_skipped_reason
        if others:
            out["muted_others"] = others
            blocked = [r for r in others if not r.get("ok")]
            if blocked:
                out["others_skipped"] = sorted(r["channel"] for r in blocked)
        return out

    async def group_toggle(self, group: str) -> dict:
        # Decide and act under the group lock, so the decision cannot be based
        # on a state another group command is just changing.
        async with self._group_lock:
            channels = await self._group_channels(group)
            if channels is None:
                return self._group_blocked(group, "toggle", "unknown group")

            reason = self._global_block_reason()
            if reason:
                return self._group_blocked(group, "toggle", reason)

            # Toggle semantics: a group counts as "active" only when ALL channels
            # are muted -> then unmute; otherwise mute. Requires all mute states.
            # Always-on channels and the main L/R output never take part.
            always_on = await self.always_on_channels()
            main = main_output_channels(self._cfg)
            toggle_channels = [ch for ch in channels if ch not in always_on and ch not in main]
            if not toggle_channels:
                return {
                    "ok": True, "group": group, "results": [], "skipped": [],
                    "protected": sorted(channels),
                }

            # Always-on channels are excluded from deciding the group's toggle state.
            unsafe, states = await self._evaluate_group(toggle_channels, require_mute_state=True)
            if unsafe:
                log.warning("BLOCKED group=%s action=toggle reason=unsafe details=%s", group, unsafe)
                return {
                    "ok": False,
                    "group": group,
                    "reason": "unsafe group operation",
                    "details": unsafe,
                }

            all_muted = all(states[ch].muted for ch in toggle_channels)  # type: ignore[union-attr]
            return await self._group_set_locked(group, channels, not all_muted)

    # -- mutes held for a fade-out (app/fade_mutes.py) -----------------------

    def held_mutes(self) -> Dict[int, float]:
        """{channel: seconds until its held mute is sent}."""
        now = time.monotonic()
        return {ch: round(max(0.0, held.due - now), 1) for ch, held in sorted(self._held.items())}

    async def held_open(self) -> List[dict]:
        """Channels whose held mute was cancelled or not sent and that are
        not seen muted since: [{channel, kind, reason, seconds, retry}]."""
        now = time.monotonic()
        out = []
        for ch in sorted(self._open):
            entry = self._open.get(ch)
            if entry is None:
                continue
            if await self._seen_muted(ch):
                self._drop_open(ch, "seen muted")
                continue
            out.append({"channel": ch, "kind": entry.kind, "reason": entry.reason,
                        "seconds": round(now - entry.since, 1), "retry": entry.retry})
        return out

    async def _seen_muted(self, channel: int) -> bool:
        cs = await self._store.get_channel(channel)
        if cs is None or cs.muted is not True:
            return False
        return check_channel_mute_state(channel, cs, self._cfg,
                                        session_epoch=self._client.session_epoch).ok

    def _hold_seconds(self, hold: Optional[Dict[int, float]]) -> Dict[int, float]:
        """The channels to hold now: the row's, plus those still held from
        before (a newer row while the music still fades keeps their time)."""
        if hold is None:
            return {}
        now = time.monotonic()
        seconds = {ch: held.due - now for ch, held in self._held.items()}
        for ch, value in hold.items():
            if ch in self._cfg.valid_channels() and isinstance(value, (int, float)) and value > 0:
                seconds[ch] = max(seconds.get(ch, 0.0), float(value))
        return {ch: min(value, MAX_HOLD_SECONDS) for ch, value in seconds.items() if value > 0}

    def _hold(self, channel: int, seconds: float, group: str,
              cs: Optional[ChannelState] = None) -> float:
        """Hold the channel's mute ``seconds``. One already held keeps its
        connection, command count and observed state (decided then, B3) and
        its timer if the end is about the same; a later end moves it. ``cs``:
        the channel as observed now (a new hold records it for a retry).
        Returns the seconds until it is sent."""
        seconds = min(max(seconds, 0.0), MAX_HOLD_SECONDS)
        now = time.monotonic()
        due = now + seconds
        held = self._held.get(channel)
        if held is not None:
            if due <= held.due + HOLD_SAME_SECONDS:
                return round(max(0.0, held.due - now), 1)  # unchanged: same timer, no log
            epoch, generation, seen, changes = held.epoch, held.generation, held.seen, held.changes
            self._drop_held(channel, None)
            label = "extended to"
        else:
            epoch, generation = self._client.session_epoch, self._generation.get(channel, 0)
            known = cs is not None and check_channel_send(channel, cs, self._cfg, session_epoch=epoch,
                                                          require_mute_state=True).ok
            seen = (cs.fader_hex, cs.muted, cs.solo) if known else None
            changes = self._store.change_count(channel)
            label = "for"
        self._drop_open(channel, None)  # a new hold replaces an old warning
        held = HeldMute(due=due, epoch=epoch, generation=generation, group=group, seen=seen, changes=changes)
        held.task = asyncio.create_task(self._send_held_after(channel, held.token, seconds))
        self._held[channel] = held
        log.info("HELD channel=%s action=mute %s %.1fs (music fading out; %s)", channel, label, seconds,
                 f"group={group}" if group != "fade-out started" else group)
        return round(seconds, 1)

    def extend_held(self, channels, seconds: float) -> None:
        """A fade-out just started on these channels (a stop key): a mute
        still held for them waits until it is over (same connection and
        command count as when it was held)."""
        for ch in channels:
            if ch in self._held:
                self._hold(ch, seconds, "fade-out started")

    def _drop_held(self, channel: int, reason: Optional[str]) -> None:
        held = self._held.pop(channel, None)
        if held is None:
            return
        if held.task is not None and held.task is not asyncio.current_task():
            held.task.cancel()
        if reason:
            log.info("HELD mute of channel=%s dropped: %s", channel, reason)

    def cancel_held(self, reason: str) -> None:
        """Panic: drop every held mute, nothing is sent, and no retry ever
        (also for one already waiting). The channels are reported as
        possibly open."""
        for ch in list(self._held):
            held = self._held[ch]
            self._drop_held(ch, None)
            log.warning("HELD mute of channel=%s cancelled, nothing sent: %s", ch, reason)
            self._note_open(ch, "cancelled", reason, held, no_retry="panic")
        for ch, entry in self._open.items():
            if entry.retry == "waiting":
                self._stop_retry(ch, entry, "panic")

    # -- held mutes that did not go out ------------------------------------

    def _note_open(self, channel: int, kind: str, reason: str, held: HeldMute, *,
                   generation: Optional[int] = None, no_retry: Optional[str] = None) -> None:
        """The held mute did not go out: warn, and retry once only if the
        channel stays exactly as it was when held (_retry_blocker)."""
        self._drop_open(channel, None)
        entry = OpenAfterHold(kind=kind, reason=reason, since=time.monotonic(),
                              generation=held.generation if generation is None else generation,
                              not_before=held.due, epoch=held.epoch, seen=held.seen, changes=held.changes)
        if self._generation.get(channel, 0) != entry.generation:
            entry.retry = "newer command"
        elif no_retry:
            entry.retry = no_retry
        elif entry.seen is None:
            entry.retry = "off"  # not fully known when held: nothing to compare with
        else:
            try:
                entry.task = asyncio.get_running_loop().create_task(self._retry_open(channel, entry.token))
            except RuntimeError:  # no event loop (never in the service)
                entry.retry = "off"
        self._open[channel] = entry
        log.warning("HELD mute of channel=%s: channel may still be OPEN (%s); retry: %s",
                    channel, reason, entry.retry)

    def _stop_retry(self, channel: int, entry: OpenAfterHold, why: str) -> None:
        entry.retry = why
        if entry.task is not None and entry.task is not asyncio.current_task():
            entry.task.cancel()
        entry.task = None
        log.warning("HELD mute of channel=%s: no retry (%s), channel may still be OPEN", channel, why)

    async def _retry_blocker(self, channel: int, entry: OpenAfterHold) -> Optional[str]:
        """Why the retry is off for good, or None. Panic, a reconnect, a
        newer command or any change of the channel since the hold (seen at
        the console or sent by the service, even if put back since)."""
        if self._generation.get(channel, 0) != entry.generation:
            return "newer command"
        if not self._enabled:
            return "panic"
        if self._client.session_epoch != entry.epoch:
            return "reconnect"
        if self._store.change_count(channel) != entry.changes:
            return "changed"
        cs = await self._store.get_channel(channel)
        if cs is None or (cs.fader_hex, cs.muted, cs.solo) != entry.seen:
            return "changed"
        return None

    def _drop_open(self, channel: int, reason: Optional[str]) -> None:
        entry = self._open.pop(channel, None)
        if entry is None:
            return
        if entry.task is not None and entry.task is not asyncio.current_task():
            entry.task.cancel()
        if reason:
            log.info("HELD mute of channel=%s: warning cleared (%s)", channel, reason)

    async def _retry_open(self, channel: int, token: str) -> None:
        """Try the mute once more when it may be sent (no panic, a live
        link, the fade over), only while the channel is exactly as it was
        when held (_retry_blocker). Only within RETRY_WINDOW_SECONDS."""
        try:
            while True:
                await asyncio.sleep(RETRY_POLL_SECONDS)
                entry = self._open.get(channel)
                if entry is None or entry.token != token:
                    return
                why = await self._retry_blocker(channel, entry)
                if why:
                    self._stop_retry(channel, entry, why)
                    return
                if time.monotonic() - entry.since > RETRY_WINDOW_SECONDS:
                    self._stop_retry(channel, entry, "expired")
                    return
                if time.monotonic() < entry.not_before:
                    continue  # the music is still fading out
                if self._global_block_reason() is not None:
                    continue  # no live link (same connection): wait
                cs = await self._store.get_channel(channel)
                if not check_channel_send(channel, cs, self._cfg, session_epoch=self._client.session_epoch,
                                          require_mute_state=True).ok:
                    continue
                if await self._send_retry(channel, token):
                    return
        except asyncio.CancelledError:
            pass
        except Exception:  # noqa: BLE001 - a timer never takes the service down
            log.exception("HELD mute retry of channel=%s failed", channel)
            if (entry := self._open.get(channel)) is not None and entry.token == token:
                entry.retry = "failed"

    async def _send_retry(self, channel: int, token: str) -> bool:
        """The one retry, decided and sent under both locks, the same checks
        again. False: not possible just now, keep waiting."""
        async with self._group_lock:
            async with self._command_lock:
                entry = self._open.get(channel)
                if entry is None or entry.token != token:
                    return True
                why = await self._retry_blocker(channel, entry)
                if why:
                    self._stop_retry(channel, entry, why)
                    return True
                if self._global_block_reason() is not None:
                    return False
                cs = await self._store.get_channel(channel)
                if not check_channel_send(channel, cs, self._cfg, session_epoch=self._client.session_epoch,
                                          require_mute_state=True).ok:
                    return False
                assert cs is not None
                if cs.muted is True:
                    self._drop_open(channel, "already muted")
                    return True
                entry.task = None  # this task: _channel_set_locked's _drop_open must not cancel itself
                result = await self._channel_set_locked(channel, True)
                if result.get("ok"):
                    log.info("HELD mute of channel=%s sent on retry", channel)
                    return True
                entry.retry = "failed"
                entry.reason = f"{entry.reason}; retry: {result.get('reason', 'refused')}"
                if (still := self._open.get(channel)) is None or still.token != token:
                    self._open[channel] = entry  # keep the warning
                log.warning("HELD mute of channel=%s NOT sent on retry: %s", channel, result.get("reason"))
                return True

    async def _send_held_after(self, channel: int, token: str, seconds: float) -> None:
        try:
            await asyncio.sleep(seconds)
            await self._send_held(channel, token)
        except asyncio.CancelledError:
            pass
        except Exception as exc:  # noqa: BLE001 - a timer never takes the service down
            log.exception("HELD mute of channel=%s failed", channel)
            if (held := self._held.get(channel)) is not None and held.token == token:
                self._held.pop(channel, None)
                self._note_open(channel, "failed", f"internal error: {exc}", held)

    async def _send_held(self, channel: int, token: str) -> dict:
        """The fade is over: mute the channel, through the normal checks,
        unless a newer command replaced the held mute, panic or a lost
        connection cancelled it, or the channel's state is not known.
        Decided and sent under both locks (group, then command), so no
        single-channel command can come between the check and the send
        (B1). Not sent for any reason but a newer command or "already
        muted": the channel is noted as still open (held_open)."""
        async with self._group_lock:
            async with self._command_lock:
                held = self._held.get(channel)
                if held is None or held.token != token:
                    return {"ok": False, "channel": channel, "reason": "superseded"}
                self._held.pop(channel, None)
                if self._generation.get(channel, 0) != held.generation:
                    log.info("HELD mute of channel=%s dropped: a newer command for the channel", channel)
                    return {"ok": False, "channel": channel, "reason": "superseded"}
                reason = self._global_block_reason()
                if reason is None and self._client.session_epoch != held.epoch:
                    reason = "connection renewed since it was held"
                if reason:
                    log.warning("HELD mute of channel=%s NOT sent: %s", channel, reason)
                    # Panic and a lost or renewed connection: no retry. A stale
                    # link on the same connection may come back unchanged.
                    no_retry = ("panic" if not self._enabled
                                else "reconnect" if (self._client.session_epoch != held.epoch
                                                     or not self._client.connected) else None)
                    self._note_open(channel, "failed", reason, held, no_retry=no_retry)
                    return self._blocked(channel, "held-mute", reason)
                cs, blocked = await self._checked_state(channel, "held-mute", require_mute_state=True)
                if blocked:
                    # Not fully known any more: the console showed other values.
                    log.warning("HELD mute of channel=%s NOT sent: %s", channel, blocked.get("reason"))
                    self._note_open(channel, "failed", blocked.get("reason", "blocked"), held, no_retry="changed")
                    return blocked
                assert cs is not None
                if cs.muted is True:
                    log.info("HELD mute of channel=%s: already muted, nothing sent", channel)
                    return {"ok": True, "channel": channel, "target_muted": True, "already": True}
                result = await self._channel_set_locked(channel, True)
                if not result.get("ok"):
                    # Its own command counted: the count after it, so a retry may follow.
                    self._note_open(channel, "failed", result.get("reason", "refused"), held,
                                    generation=self._generation.get(channel, 0))
            log.info("HELD mute of channel=%s sent after the fade: %s", channel,
                     "ok" if result.get("ok") else result.get("reason"))
            return result

    async def group_recall_faders(self, group: str, stored: dict) -> dict:
        """Move the channels a program row is about to open to the group's
        stored fader values ("Use" for each channel with a value in
        app/group_presets.py; the row does this before it unmutes the group).

        Only channels observed MUTED now are moved: a channel that is
        already open keeps its level (one the technician raised must not
        jump back). Always-on channels and the main L/R output are never
        moved. All or nothing, before the first byte: every stored channel
        must be in the group, its stored value a real fader position
        (0..1000), and its fader, mute and solo observed on the current
        connection (a fader write also writes mute and solo, sent back as
        observed); no panic, a live link. One unknown or unsafe channel
        blocks them all. Then each muted one goes through
        channel_recall_fader, the path of the "Use" key, with its own check
        at sending (still muted, under the command lock: opened by hand in
        between, it is left alone); if one is refused then (the link dropped
        meanwhile), the rest is not sent and the answer says how far it came.
        Channels with no stored value are left as they are.
        ``stored``: {channel: fader_hex}."""
        async with self._group_lock:
            channels = await self._group_channels(group)
            if channels is None:
                return self._group_blocked(group, "faders", "unknown group")
            wanted = {}
            for key, fader_hex in stored.items():
                try:
                    channel = int(key)
                except (TypeError, ValueError):
                    return self._group_blocked(group, "faders", "invalid stored channel", channel=key)
                if channel not in channels:
                    continue  # left the group since its value was saved
                if fader_hex_to_value(fader_hex) is None:
                    return self._group_blocked(group, "faders", "invalid stored fader value", channel=channel)
                wanted[channel] = fader_hex
            if not wanted:
                return {"ok": True, "group": group, "results": [], "channels": []}
            reason = self._global_block_reason()
            if reason:
                return self._group_blocked(group, "faders", reason)
            if self._channel_preferences is not None and not self._channel_preferences.readable:
                return self._group_blocked(group, "faders",
                                           "always-on channels unknown (preferences file unreadable)")
            keep = await self.always_on_channels() | main_output_channels(self._cfg)
            protected = sorted(set(wanted) & keep)
            candidates = sorted(set(wanted) - keep)
            unsafe, states = await self._evaluate_group(candidates, require_mute_state=True)
            if unsafe:
                # Never partial, whatever allow_partial_groups says.
                log.warning("BLOCKED group=%s action=faders reason=unsafe details=%s", group, unsafe)
                return {"ok": False, "group": group, "reason": "unsafe group operation", "details": unsafe}
            order = [ch for ch in candidates if states[ch].muted is True]
            left_open = [ch for ch in candidates if states[ch].muted is not True]
            extra = {"protected": protected, "left_open": left_open}
            delay = self._cfg.safety.group_send_delay_ms / 1000.0
            results: List[dict] = []
            for channel in order:
                if results:
                    await asyncio.sleep(delay)
                result = await self.channel_recall_fader(channel, wanted[channel], only_muted=True)
                results.append(result)
                if not result.get("ok"):
                    log.warning("group=%s action=faders stopped at channel=%s (%s of %s sent): %s",
                                group, channel, len(results) - 1, len(order), result.get("reason"))
                    return {"ok": False, "group": group, "channels": order, "results": results,
                            "sent": len(results) - 1, **extra,
                            "reason": f"stopped at channel {channel}: {result.get('reason', 'refused')}"}
                if result.get("skipped") == "open":
                    left_open.append(channel)
            sent = [r["channel"] for r in results if r.get("ok") and not r.get("skipped")]
            log.info("group=%s action=faders channels=%s set to their stored values (left open: %s, "
                     "protected: %s)", group, sent, sorted(left_open) or "-", protected or "-")
            return {"ok": True, "group": group, "channels": sent, "results": results, "sent": len(sent),
                    "protected": protected, "left_open": sorted(left_open)}

    async def create_group_from_current_status(self, name: str) -> dict:
        if not self._client.connected:
            return {"ok": False, "reason": "no mixer connection"}

        channels = []
        fader_hex = {}
        unsafe = []
        main = main_output_channels(self._cfg)
        for channel in self._cfg.all_channels():
            if channel in main:
                continue  # a group never switches the main L/R output
            state = await self._store.get_channel(channel)
            mute_safety = check_channel_mute_state(
                channel, state, self._cfg,
                session_epoch=self._client.session_epoch,
            )
            if not mute_safety.ok:
                unsafe.append(mute_safety.as_detail(channel))
                continue
            if state.muted:
                continue

            fader_safety = check_channel_send(
                channel, state, self._cfg, session_epoch=self._client.session_epoch
            )
            if not fader_safety.ok:
                unsafe.append(fader_safety.as_detail(channel))
                continue
            channels.append(channel)
            fader_hex[str(channel)] = state.fader_hex

        if unsafe:
            return {
                "ok": False,
                "reason": "cannot capture current channel state",
                "details": unsafe,
            }
        if not channels:
            return {"ok": False, "reason": "no unmuted channels"}

        try:
            await self._groups.create(name, channels)
        except GroupError as exc:
            return {"ok": False, "reason": str(exc)}
        return {"ok": True, "group": name.strip(), "channels": channels, "fader_hex": fader_hex}


def _act(muted: bool) -> str:
    return "mute" if muted else "unmute"
