"""The collector supervisor: keep every stream recording, forever.

This is the piece that turns Phase 0's fail-loud scripts into an always-on
service. Each venue module exposes run_once() — one session, no retry logic —
and this module decides what happens when a session ends.

    python -m tempo.collector --once    run each stream for one session
                                        (today's behavior: ends on first drop)
    python -m tempo.collector           run forever via supervise() — EUGENE'S
                                        COMPONENT, stubbed below

supervise() is deliberately left unimplemented: the reconnect loop is one of
the project's hand-written components (see the learning contract in the
master plan). The spec in its docstring is complete; everything around it
already works, and --once proves it.
"""

import argparse
import asyncio
import logging
import signal
import tempfile
from collections.abc import Awaitable, Callable

from . import config as config_mod
from . import kalshi, polymarket
from .config import Config
from .recorder import Recorder
from .signing import sign_request

log = logging.getLogger("tempo.collector")

# A stream is a name plus an async callable of (Config, Recorder) that runs
# one session and returns on clean close / raises on failure.
Stream = Callable[[Config, Recorder], Awaitable[None]]

STREAMS: dict[str, Stream] = {
    "kalshi_ws": kalshi.run_once,
    "polymarket_ws": polymarket.run_once,
}

# What each stream subscribes to. A stream whose list is empty is not started:
# there is nothing to record, and an empty subscription is at best a wasted
# connection.
WATCHED: dict[str, Callable[[Config], list[str]]] = {
    "kalshi_ws": lambda config: config.kalshi_tickers,
    "polymarket_ws": lambda config: config.polymarket_tokens,
}


async def supervise(name: str, stream: Stream, config: Config, recorder: Recorder) -> None:
    """Run one stream forever: reconnect on every exit, with backoff. STUB.

    Spec (implement me):
    - Loop forever. Each iteration awaits stream(config, recorder).
    - If it returns cleanly (server closed politely): log it, reconnect after
      a SHORT fixed delay (~1s) — clean closes are routine (deploys,
      rebalances), not failures.
    - If it raises: log the exception WITH traceback, then reconnect with
      EXPONENTIAL BACKOFF — delay starts at 1s and doubles per consecutive
      failure, capped at 60s.
    - Add JITTER: multiply each delay by random.uniform(0.5, 1.5). Why: if
      the venue restarts, every client reconnects at once; jitter spreads the
      stampede (and spreads OUR two streams apart).
    - RESET the backoff to 1s after a session survives longer than 60s —
      a long-lived session proves the connection was healthy, so the next
      failure is a fresh incident, not a continuation.
    - Never let an exception escape this function: supervise() crashing is
      the collector dying, which is the one unacceptable outcome. (asyncio
      CancelledError is the exception to the rule: let it propagate so
      shutdown works.)

    Interview question this answers: "what happens when your feed drops at
    2am?" — and after implementing it you'll have the real answer.
    """
    raise NotImplementedError("supervise() is Eugene's component — spec above")


def check_kalshi_key(config: Config) -> None:
    """Stop at startup if the Kalshi private key cannot sign a request.

    Without this, a wrong KALSHI_KEY_PATH (typo, unmounted Docker volume,
    password-protected key) only shows up inside the first Kalshi session —
    after the Polymarket stream is already running, and as an error a
    reconnect loop would retry forever although no retry can fix it. Signing
    a throwaway message here exercises the same code path a real connect uses.
    """
    try:
        sign_request(config.kalshi_key_path, 0, "GET", "/")
    except (OSError, ValueError, TypeError) as exc:
        raise SystemExit(
            f"cannot use the Kalshi private key at KALSHI_KEY_PATH={config.kalshi_key_path}: {exc}"
        ) from exc


def check_raw_dir(config: Config) -> None:
    """Stop at startup if the raw directory cannot be created or written to.

    The Recorder only opens its file when the first message arrives. So a
    raw directory we may not write to (a folder owned by another user, a
    read-only mount, TEMPO_RAW_DIR pointing at a file) shows up inside a
    session, as an error a reconnect loop would retry forever although no
    retry can fix it, and every message that arrives meanwhile is lost.
    Creating the directory and one throwaway file here is the same thing
    the Recorder will do later.
    """
    try:
        config.raw_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryFile(dir=config.raw_dir):
            pass   # created and deleted again; nothing is left behind
    except OSError as exc:
        raise SystemExit(f"cannot write raw data to {config.raw_dir} (TEMPO_RAW_DIR): {exc}") from exc


def stop_on_sigterm() -> None:
    """Make SIGTERM end the collector the way Ctrl-C does: cancel, then tidy up.

    SIGTERM is what "docker compose down" and "docker stop" send. Python has
    no handler for it by default, and inside a container the collector is
    process 1, which the kernel only signals when a handler is installed: so
    without this Docker waits ten seconds and then kills the process. With it
    the task running run() is cancelled, which cancels every stream and
    reaches the finally block that closes the raw files.
    """
    task = asyncio.current_task()

    def stop() -> None:
        log.info("SIGTERM received, stopping")
        task.cancel()

    try:
        asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, stop)
    except (NotImplementedError, RuntimeError, ValueError):
        # Windows has no add_signal_handler, and it only works in the main
        # thread. Ctrl-C still stops the collector in both cases.
        pass


async def run(once: bool) -> None:
    try:
        config = config_mod.load()
    except ValueError as exc:
        # config.load() explains every problem it finds in one sentence (a
        # missing .env value, a watchlist that is not valid JSON, ...). Exit
        # with that sentence instead of a traceback that buries it.
        raise SystemExit(f"cannot start the collector: {exc}") from None
    skipped = [name for name in STREAMS if not WATCHED[name](config)]
    if len(skipped) == len(STREAMS):
        raise SystemExit("watchlist.json lists no markets — nothing to record")
    for name in skipped:
        log.warning("%s: nothing in the watchlist for this venue, stream not started", name)
    if "kalshi_ws" not in skipped:
        check_kalshi_key(config)
    check_raw_dir(config)
    streams = {
        name: (fn, Recorder(name, config.raw_dir))
        for name, fn in STREAMS.items()
        if name not in skipped
    }
    log.info(
        "collector starting: %d kalshi tickers, %d polymarket tokens, once=%s",
        len(config.kalshi_tickers), len(config.polymarket_tokens), once,
    )
    stop_on_sigterm()
    try:
        async with asyncio.TaskGroup() as tg:
            for name, (fn, recorder) in streams.items():
                if once:
                    tg.create_task(fn(config, recorder), name=name)
                else:
                    tg.create_task(supervise(name, fn, config, recorder), name=name)
    finally:
        for _, recorder in streams.values():
            recorder.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true", help="one session per stream, no reconnect")
    args = parser.parse_args()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    try:
        asyncio.run(run(once=args.once))
    except (KeyboardInterrupt, asyncio.CancelledError):
        # Ctrl-C or SIGTERM: somebody asked the collector to stop. By the
        # time we get here asyncio has cancelled every stream and run() has
        # closed the raw files, so say so in one line instead of ending on a
        # traceback that looks like a crash.
        log.info("collector stopped on request; raw files closed")


if __name__ == "__main__":
    main()
