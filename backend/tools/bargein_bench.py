"""Automated barge-in benchmark against the real stack: TalkIMS API → LiveKit Cloud → worker.

A synthetic participant joins a TalkIMS room exactly like the browser (token from the API),
publishes a microphone track, speaks pre-generated clips over the agent and measures the
agent audio it receives. The worker must run with TALKIMS_BARGEIN_DIAGNOSTICS=true so its
T1–T4 timings arrive on the ``talkims.bargein`` data topic.

    T0  first sample of the interrupting clip enters the outgoing track (exact)
    T5  the received agent audio goes silent and stays silent (≥ SILENCE_RUN_S)

Both processes must run on the same machine: worker and harness timestamps are joined on
the system wall clock. The harness has no loudspeaker, so echo is not exercised.

Usage (from backend/):
    uv run python tools/bargein_bench.py --label vad-300 --sessions 10 --parallel 3
"""

from __future__ import annotations

import argparse
import asyncio
import json
import random
import statistics
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

import aiohttp
import numpy as np
from livekit import rtc

SR = 48_000
FRAME_S = 0.01
FRAME_N = int(SR * FRAME_S)
SILENCE_RMS = 0.004  # ≈ -48 dBFS
SILENCE_RUN_S = 0.6  # longer than bulbul's pauses between sentences
CACHE = Path(__file__).resolve().parent.parent / ".cache" / "bargein"

# name -> (language, text). Interrupting clips are also questions, so the agent's answer
# becomes the speech for the next trial.
CLIPS: dict[str, tuple[str, str]] = {
    "en_interrupt": ("en-IN", "Wait, stop. Tell me about the history of Mumbai instead."),
    "hi_interrupt": ("hi-IN", "रुको, मुझे दिल्ली के इतिहास के बारे में बताओ।"),
    "hinglish_interrupt": ("en-IN", "Ek minute ruko, mujhe Jaipur ke baare mein batao."),
    "ask_long": ("en-IN", "Tell me about the history of the Indian railways."),
    "ask_short": ("en-IN", "What is the capital of France?"),
    "haan": ("hi-IN", "हाँ"),
    "nahi": ("hi-IN", "नहीं"),
    "rukho": ("hi-IN", "रुको"),
    "okay": ("en-IN", "Okay."),
    "bystander": ("en-IN", "The delivery truck is waiting at gate number four."),
}

# Each session: greeting interrupt, then one of each scenario. Order is fixed so every
# scenario gets the same number of runs per session.
SCRIPT = [
    ("greeting", "en_interrupt"),
    ("long_en", "en_interrupt"),
    ("long_hi", "hi_interrupt"),
    ("long_hinglish", "hinglish_interrupt"),
    ("stop_button", None),
    ("backchannel_haan", "haan"),
    ("short_word_nahi", "nahi"),
    ("short_word_rukho", "rukho"),
    ("backchannel_okay", "okay"),
    ("noise", "noise"),
    ("competing_speech", "bystander_far"),
    ("short_response", "en_interrupt"),
]
FALSE_TRIGGER_SCENARIOS = {
    "backchannel_haan",
    "backchannel_okay",
    "noise",
    "competing_speech",
    "short_word_nahi",
    "short_word_rukho",
}


@dataclass
class Trial:
    label: str
    session: int
    room: str
    scenario: str
    clip: str | None
    t0_wall: float | None = None
    t5_wall: float | None = None
    total_ms: float | None = None
    agent_paused: bool | None = None
    agent_new_turn: bool | None = None
    worker: dict | None = None
    error: str | None = None
    states: list = field(default_factory=list)


# --- clips ------------------------------------------------------------------------


async def ensure_clips(sarvam_key: str) -> dict[str, np.ndarray]:
    from livekit.plugins import sarvam

    CACHE.mkdir(parents=True, exist_ok=True)
    out: dict[str, np.ndarray] = {}
    async with aiohttp.ClientSession() as http:
        for name, (lang, text) in CLIPS.items():
            path = CACHE / f"{name}.npy"
            if not path.exists():
                tts = sarvam.TTS(
                    model="bulbul:v4-flash",
                    target_language_code=lang,
                    api_key=sarvam_key,
                    http_session=http,
                    speech_sample_rate=24_000,
                )
                chunks = []
                async for ev in tts.synthesize(text):
                    chunks.append(np.frombuffer(ev.frame.data, dtype=np.int16))
                await tts.aclose()
                pcm24 = np.concatenate(chunks).astype(np.float32) / 32768
                pcm48 = np.interp(
                    np.arange(len(pcm24) * 2) / 2, np.arange(len(pcm24)), pcm24
                ).astype(np.float32)
                np.save(path, _trim(pcm48))
            out[name] = np.load(path)
    rng = np.random.default_rng(7)
    out["noise"] = _pink_noise(rng, 3.0, rms=0.03)  # steady machine-like noise
    far = out["bystander"] * 0.2  # ≈ -14 dB: someone talking a few metres away
    out["bystander_far"] = (far + _pink_noise(rng, len(far) / SR, rms=0.01)).astype(np.float32)
    return out


def _trim(x: np.ndarray, thr: float = 0.01) -> np.ndarray:
    idx = np.flatnonzero(np.abs(x) > thr)
    return x[idx[0] : idx[-1] + 1] if len(idx) else x


def _pink_noise(rng: np.random.Generator, seconds: float, rms: float) -> np.ndarray:
    n = int(seconds * SR)
    spec = np.fft.rfft(rng.standard_normal(n))
    f = np.arange(len(spec))
    f[0] = 1
    pink = np.fft.irfft(spec / np.sqrt(f), n)
    return (pink / np.sqrt(np.mean(pink**2)) * rms).astype(np.float32)


# --- one synthetic participant ----------------------------------------------------------


class Client:
    def __init__(self, label: str, idx: int, clips: dict[str, np.ndarray]):
        self.label, self.idx, self.clips = label, idx, clips
        self.room = rtc.Room()
        self.source = rtc.AudioSource(SR, 1, queue_size_ms=40)
        self.pending: np.ndarray | None = None
        self.clip_started = asyncio.Event()
        self.clip_t0: tuple[float, float] | None = None  # (wall, mono)
        self.rms_log: list[tuple[float, float]] = []  # (mono, rms)
        self.audible_since: float | None = None
        self.agent_identity: str | None = None
        self.state = "initializing"
        self.state_log: list[tuple[float, str]] = []  # (mono, state)
        self.worker_records: list[dict] = []
        self._tasks: list[asyncio.Task] = []

    @staticmethod
    def mono() -> float:
        return time.perf_counter()

    async def connect(self, api: str) -> None:
        async with aiohttp.ClientSession() as http:
            for attempt in range(8):
                async with http.post(f"{api}/api/voice/session") as r:
                    if r.status == 429:
                        await asyncio.sleep(8 + attempt * 4)
                        continue
                    r.raise_for_status()
                    grant = await r.json()
                    break
            else:
                raise RuntimeError("API rate limit")

        @self.room.on("track_subscribed")
        def _sub(track, _pub, participant):
            if track.kind == rtc.TrackKind.KIND_AUDIO:
                self._tasks.append(asyncio.create_task(self._listen(track)))

        @self.room.on("participant_attributes_changed")
        def _attrs(_changed, participant):
            st = participant.attributes.get("lk.agent.state")
            if st and st != self.state:
                self.state = st
                self.state_log.append((self.mono(), st))

        @self.room.on("data_received")
        def _data(packet: rtc.DataPacket):
            if packet.topic == "talkims.bargein":
                self.worker_records.append(json.loads(packet.data))

        await self.room.connect(grant["server_url"], grant["participant_token"])
        track = rtc.LocalAudioTrack.create_audio_track("mic", self.source)
        opts = rtc.TrackPublishOptions(source=rtc.TrackSource.SOURCE_MICROPHONE)
        await self.room.local_participant.publish_track(track, opts)
        self._tasks.append(asyncio.create_task(self._speak_loop()))
        deadline = self.mono() + 20
        while self.agent_identity is None and self.mono() < deadline:
            for p in self.room.remote_participants.values():
                if p.kind == rtc.ParticipantKind.PARTICIPANT_KIND_AGENT:
                    self.agent_identity = p.identity
            await asyncio.sleep(0.05)
        if self.agent_identity is None:
            raise RuntimeError("agent did not join")

    async def close(self) -> None:
        for t in self._tasks:
            t.cancel()
        await self.room.disconnect()

    async def _speak_loop(self) -> None:
        # real-time pacing; silence unless a clip is pending
        next_t = self.mono()
        pos = 0
        while True:
            buf = np.zeros(FRAME_N, dtype=np.float32)
            if self.pending is not None:
                if pos == 0:
                    self.clip_t0 = (time.time(), self.mono())
                    self.clip_started.set()
                chunk = self.pending[pos : pos + FRAME_N]
                buf[: len(chunk)] = chunk
                pos += FRAME_N
                if pos >= len(self.pending):
                    self.pending, pos = None, 0
            frame = rtc.AudioFrame(
                (np.clip(buf, -1, 1) * 32767).astype(np.int16).tobytes(), SR, 1, FRAME_N
            )
            await self.source.capture_frame(frame)
            next_t += FRAME_S
            await asyncio.sleep(max(0.0, next_t - self.mono()))

    async def _listen(self, track: rtc.Track) -> None:
        stream = rtc.AudioStream(track, sample_rate=SR, num_channels=1)
        async for ev in stream:
            x = np.frombuffer(ev.frame.data, dtype=np.int16).astype(np.float32) / 32768
            rms = float(np.sqrt(np.mean(x * x))) if len(x) else 0.0
            now = self.mono()
            self.rms_log.append((now, rms))
            if rms >= SILENCE_RMS:
                self.audible_since = self.audible_since or now
            elif self.audible_since and self._silent_for(now) >= 0.3:
                self.audible_since = None
            if len(self.rms_log) > 6000:
                del self.rms_log[:3000]

    def _silent_for(self, now: float) -> float:
        t = now
        for m, r in reversed(self.rms_log):
            if r >= SILENCE_RMS:
                return now - m
            t = m
        return now - t

    async def say(self, clip: str) -> tuple[float, float]:
        self.clip_started.clear()
        self.pending = self.clips[clip]
        await self.clip_started.wait()
        assert self.clip_t0
        return self.clip_t0

    async def wait_agent_audible(self, min_s: float, timeout: float = 25) -> bool:
        deadline = self.mono() + timeout
        while self.mono() < deadline:
            if (
                self.state == "speaking"
                and self.audible_since
                and self.mono() - self.audible_since >= min_s
            ):
                return True
            await asyncio.sleep(0.01)
        return False

    async def wait_listening(self, timeout: float = 30) -> None:
        deadline = self.mono() + timeout
        while self.mono() < deadline and self.state in ("speaking", "thinking"):
            await asyncio.sleep(0.05)

    def silence_start_after(self, t0: float, horizon: float) -> float | None:
        """Start of the first ≥SILENCE_RUN_S silent run beginning after t0."""
        run_start = None
        for m, r in self.rms_log:
            if m < t0:
                continue
            if m > t0 + horizon:
                break
            if r < SILENCE_RMS:
                run_start = run_start or m
                if m - run_start >= SILENCE_RUN_S:
                    return run_start
            else:
                run_start = None
        return None

    def worker_record_near(self, wall: float) -> dict | None:
        def ref(rec: dict) -> float | None:
            return rec.get("t2") if rec.get("trigger") == "stop_button" else rec.get("t1")

        near = [
            r
            for r in self.worker_records
            if (x := ref(r)) is not None and -0.3 <= x - wall <= 3.0
        ]
        return min(near, key=lambda r: abs(ref(r) - wall)) if near else None


# --- scenarios --------------------------------------------------------------------------


async def run_session(label: str, idx: int, clips, api: str, out: list[Trial]) -> None:
    c = Client(label, idx, clips)
    rng = random.Random(1000 + idx)
    try:
        await c.connect(api)
    except Exception as e:
        out.append(Trial(label, idx, "", "connect", None, error=str(e)))
        return
    room = c.room.name
    try:
        for scenario, clip in SCRIPT:
            t = Trial(label, idx, room, scenario, clip)
            try:
                await _run_trial(c, t, rng)
            except Exception as e:
                t.error = f"{type(e).__name__}: {e}"
            out.append(t)
            _print_trial(t)
    finally:
        await c.close()


async def _ensure_agent_talking(c: Client, prompt: str) -> None:
    """Make sure a reply is coming: ask a question if the agent is idle."""
    if c.state not in ("speaking", "thinking"):
        await c.wait_listening(5)
        await c.say(prompt)


async def _run_trial(c: Client, t: Trial, rng: random.Random) -> None:
    if t.scenario == "greeting":
        ok = await c.wait_agent_audible(rng.uniform(0.2, 1.0))
    elif t.scenario == "short_response":
        await c.wait_listening()
        await c.say("ask_short")
        ok = await c.wait_agent_audible(rng.uniform(0.2, 0.6))
    else:
        await _ensure_agent_talking(c, "ask_long")
        ok = await c.wait_agent_audible(rng.uniform(0.8, 2.0))
    if not ok:
        t.error = "agent never spoke"
        return

    state_mark = len(c.state_log)
    if t.scenario == "stop_button":
        wall, mono = time.time(), c.mono()
        await c.room.local_participant.perform_rpc(
            destination_identity=c.agent_identity, method="talkims.interrupt", payload=""
        )
    else:
        assert t.clip
        wall, mono = await c.say(t.clip)
    t.t0_wall = wall

    await asyncio.sleep(4.0)
    states = [s for _, s in c.state_log[state_mark:]]
    t.states = states
    t.agent_paused = "listening" in states
    t.agent_new_turn = "thinking" in states
    silent_at = c.silence_start_after(mono, horizon=4.0)
    if silent_at is not None and (t.agent_paused or t.scenario == "stop_button"):
        t.t5_wall = wall + (silent_at - mono)
        t.total_ms = round((silent_at - mono) * 1000, 1)
    t.worker = c.worker_record_near(wall)


def _print_trial(t: Trial) -> None:
    w = t.worker or {}
    print(
        f"[{t.label} s{t.session:02d}] {t.scenario:<20} total={t.total_ms!s:>7}ms "
        f"paused={t.agent_paused} new_turn={t.agent_new_turn} "
        f"worker={w.get('outcome')} t2-t0={_d(w, 't0', 't2')} err={t.error}",
        flush=True,
    )


def _d(w: dict, a: str, b: str):
    if w.get(a) is None or w.get(b) is None:
        return None
    return round((w[b] - w[a]) * 1000)


# --- summary ----------------------------------------------------------------------------


def summarize(trials: list[Trial]) -> dict:
    by: dict[str, list[Trial]] = {}
    for t in trials:
        by.setdefault(t.scenario, []).append(t)
    summary = {}
    for scen, ts in by.items():
        ok = [t for t in ts if not t.error]
        if scen in FALSE_TRIGGER_SCENARIOS:
            summary[scen] = {
                "runs": len(ok),
                "paused": sum(bool(t.agent_paused) for t in ok),
                "new_turn": sum(bool(t.agent_new_turn) for t in ok),
                "worker_outcomes": _count(
                    t.worker.get("outcome") if t.worker else "none" for t in ok
                ),
            }
            continue
        totals = sorted(t.total_ms for t in ok if t.total_ms is not None)
        acc = [
            (t.t5_wall - t.worker["t4"]) * 1000
            for t in ok
            if t.worker and t.worker.get("t4") and t.t5_wall
        ]
        det = [
            (t.worker["t2"] - t.t0_wall) * 1000
            for t in ok
            if t.worker and t.worker.get("t2") and t.t0_wall
        ]
        summary[scen] = {
            "runs": len(ok),
            "stopped": len(totals),
            "total_ms": _stats(totals),
            "t2_minus_t0_ms": _stats(det),
            "t5_minus_t4_ms": _stats(acc),
        }
    return summary


def _count(it) -> dict:
    out: dict = {}
    for x in it:
        out[x] = out.get(x, 0) + 1
    return out


def _stats(xs: list[float]) -> dict | None:
    if not xs:
        return None
    xs = sorted(xs)
    p90 = xs[min(len(xs) - 1, int(round(0.9 * (len(xs) - 1))))]
    return {
        "n": len(xs),
        "p50": round(statistics.median(xs)),
        "p90": round(p90),
        "min": round(xs[0]),
        "max": round(xs[-1]),
    }


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--label", required=True)
    ap.add_argument("--sessions", type=int, default=10)
    ap.add_argument("--parallel", type=int, default=3)
    ap.add_argument("--api", default="http://localhost:8000")
    ap.add_argument("--only", nargs="*", help="limit to these scenarios")
    args = ap.parse_args()

    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
    from talkims.platform.config import WorkerSettings

    key = WorkerSettings().sarvam_api_key  # type: ignore[call-arg]
    assert key, "SARVAM_API_KEY missing"
    clips = await ensure_clips(key.get_secret_value())
    if args.only:
        keep = set(args.only) | {"greeting"}
        SCRIPT[:] = [s for s in SCRIPT if s[0] in keep]

    trials: list[Trial] = []
    sem = asyncio.Semaphore(args.parallel)

    async def one(i: int) -> None:
        async with sem:
            await run_session(args.label, i, clips, args.api, trials)
            await asyncio.sleep(2)

    await asyncio.gather(*(one(i) for i in range(args.sessions)))

    results = CACHE / "results"
    results.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    (results / f"{args.label}-{stamp}.jsonl").write_text(
        "\n".join(json.dumps(asdict(t)) for t in trials)
    )
    summary = summarize(trials)
    (results / f"{args.label}-{stamp}-summary.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
