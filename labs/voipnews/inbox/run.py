"""Run two real SDK participants and a private loopback LiveKit server."""
import argparse
import asyncio
import json
import os
import secrets
import socket
import sqlite3
import subprocess
import sys
import tempfile
import wave
from contextlib import closing
from importlib.metadata import version
from pathlib import Path

from livekit import api, rtc

ROOT = Path(__file__).resolve().parent
HOST = "127.0.0.1"
MENU = {"1": "Ana", "2": "Anna"}


def token(room, identity, secret):
    grants = api.VideoGrants(room_join=True, room=room)
    return api.AccessToken("lab-key", secret).with_identity(identity).with_grants(grants).to_jwt()


def record(db, case, transcript, key):
    recipient = transcript if key is None else MENU.get(key)
    if recipient is not None:
        with db:
            db.execute("insert into inbox values (?, ?)", (case, recipient))
    row = db.execute("select recipient from inbox where case_id=?", (case,)).fetchone()
    return row[0] if row else None


async def exercise(url, room_name, credentials, server_version, transport):
    agent, caller = rtc.Room(), rtc.Room()
    received_digits, received_data, tracks = asyncio.Queue(), asyncio.Queue(), asyncio.Queue()
    agent.on("sip_dtmf_received", received_digits.put_nowait)
    agent.on("data_received", received_data.put_nowait)
    agent.on("track_subscribed", lambda track, pub, peer: tracks.put_nowait(track))
    opts = rtc.RoomOptions(connect_timeout=12)
    results = []
    try:
        await agent.connect(url, credentials["agent"], opts)
        await caller.connect(url, credentials["caller"], opts)
        print("Both participants connected", file=sys.stderr, flush=True)
        with wave.open(str(ROOT / "two.wav")) as wav:
            rate = wav.getframerate()
            assert wav.getsampwidth() == 2 and wav.getnchannels() == 1
            pcm = wav.readframes(wav.getnframes())
        src = rtc.AudioSource(rate, 1)
        track = rtc.LocalAudioTrack.create_audio_track("recorded-digit-two", src)
        await caller.local_participant.publish_track(track)
        remote = await asyncio.wait_for(tracks.get(), 8)
        stream = rtc.AudioStream.from_track(track=remote, sample_rate=rate, num_channels=1)
        async def observe_audio():
            async for event in stream:
                peak = max(map(abs, event.frame.data))
                if peak > 256:
                    return peak
            raise RuntimeError("Audio ended before any speech-level samples arrived")
        listener = asyncio.create_task(observe_audio())
        try:
            step = rate // 50
            block = step * 2
            # Give the WebRTC track a short quiet lead-in and flush the last packet.
            samples = bytes(10 * block) + pcm + bytes(10 * block)
            for offset in range(0, len(samples), block):
                chunk = samples[offset:offset + block].ljust(block, bytes(1))
                await src.capture_frame(rtc.AudioFrame(chunk, rate, 1, step))
            await src.wait_for_playout()
            peak = await asyncio.wait_for(listener, 6)
            print(f"Received audio PCM peak {peak}", file=sys.stderr, flush=True)
        finally:
            listener.cancel()
            await asyncio.gather(listener, return_exceptions=True)
            await stream.aclose()
            await src.aclose()

        trials = [
            ("trusted-transcript", None, "Ana"),
            ("two-ns", "2", "Anna"),
            ("unknown-key", "9", None),
            ("other-valid-key", "1", "Ana"),
        ]
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("create table inbox (case_id text primary key, recipient text)")
            for name, digit, expected in trials:
                # This is a repeatable recognition error injected at the tool boundary.
                await caller.local_participant.publish_data(b"Ana", reliable=True, topic=name)
                data = await asyncio.wait_for(received_data.get(), 5)
                assert data.participant.identity == "caller" and data.topic == name
                transcript = data.data.decode()
                assert transcript == "Ana"
                print(f"{name}: received caller transcript={transcript!r}", file=sys.stderr, flush=True)
                seen = None
                if digit is not None:
                    await caller.local_participant.publish_dtmf(code=int(digit), digit=digit)
                    event = await asyncio.wait_for(received_digits.get(), 5)
                    assert event.participant.identity == "caller"
                    assert event.digit == digit and event.code == int(digit)
                    seen = event.digit
                stored = record(db, name, transcript, seen)
                print(f"{name}: received key={seen!r}, inbox={stored!r}", file=sys.stderr, flush=True)
                assert stored == expected
                results.append(dict(case=name, intended="Anna", transcript=transcript,
                                    received_key=seen, stored_recipient=stored))
        return dict(room=room_name, server=server_version, sdk=version("livekit"),
                    transport=transport, fixture="two.wav", audio_input_hz=rate,
                    first_nonquiet_frame_peak=peak, results=results)
    finally:
        await caller.disconnect()
        await agent.disconnect()


async def run(server):
    secret = secrets.token_hex(32)
    with tempfile.TemporaryDirectory() as temp:
        config = Path(temp, "config.yaml")
        with closing(socket.socket()) as sock:
            sock.bind((HOST, 0))
            port = sock.getsockname()[1]
        with closing(socket.socket(type=socket.SOCK_DGRAM)) as sock:
            sock.bind((HOST, 0))
            udp = sock.getsockname()[1]
        config.touch(mode=0o600)
        config.write_text(f"port: {port}\nbind_addresses: [{HOST}]\nkeys:\n  lab-key: {secret}\n"
                          f"rtc:\n  node_ip: {HOST}\n  tcp_port: 0\n  udp_port: {udp}\n"
                          "  enable_loopback_candidate: true\n  interfaces:\n    includes: [lo]\n")
        build = subprocess.check_output([server, "--version"], text=True).strip()
        with open(Path(temp, "server.log"), "w") as log:
            proc = subprocess.Popen([server, "--config", str(config)], stdout=log, stderr=log)
            try:
                for _ in range(60):
                    if proc.poll() is not None:
                        raise RuntimeError(Path(temp, "server.log").read_text().replace(secret, "[redacted]"))
                    try:
                        with socket.create_connection((HOST, port), timeout=0.1):
                            break
                    except OSError:
                        await asyncio.sleep(0.1)
                room = "inbox-" + secrets.token_hex(5)
                credentials = {who: token(room, who, secret) for who in ("agent", "caller")}
                runner = exercise(f"ws://{HOST}:{port}", room, credentials, build, "loopback WebRTC")
                result = await asyncio.wait_for(runner, 55)
                print(json.dumps(result, indent=2))
            finally:
                proc.terminate()
                try:
                    proc.wait(timeout=4)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--server", default="livekit-server")
    parser.add_argument("--cloud", action="store_true", help="Read room URL, name and two participant tokens from environment")
    args = parser.parse_args()
    # Loopback signaling and media stay on this host, including on proxied runners.
    for key in ("NO_PROXY", "no_proxy"):
        os.environ[key] = ",".join(filter(None, [os.environ.get(key), HOST, "localhost"]))
    if args.cloud:
        credentials = {who: os.environ["LAB_TOKEN_" + who.upper()] for who in ("agent", "caller")}
        room_run = exercise(os.environ["LAB_URL"], os.environ["LAB_ROOM"], credentials,
                            "LiveKit Cloud", "hosted WebRTC")
        print(json.dumps(asyncio.run(asyncio.wait_for(room_run, 55)), indent=2))
    else:
        asyncio.run(run(args.server))
