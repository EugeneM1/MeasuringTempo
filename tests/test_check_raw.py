"""check_raw: line counts and silences in the collector's raw files. The files
are written with the real Recorder, so the format is always the one the
collector produces. No network."""

from datetime import datetime, timedelta, timezone

import pytest

from tempo import check_raw
from tempo.recorder import Recorder

START = datetime(2026, 12, 10, 20, 0, 0, tzinfo=timezone.utc)


def record(tmp_path, stream, offsets_s, start=START):
    """Write one message per offset (seconds after start) on a stream."""
    recorder = Recorder(stream, raw_dir=tmp_path)
    for n, offset in enumerate(offsets_s):
        recorder.write({"n": n}, recv=start + timedelta(seconds=offset))
    recorder.close()


def test_counts_lines_and_shows_the_first_and_last_time(tmp_path):
    record(tmp_path, "kalshi_ws", [0, 1, 2, 30])
    text, found = check_raw.report(tmp_path)
    assert found
    assert "1 stream(s), 1 file(s)" in text
    assert "kalshi_ws_2026-12-10.jsonl          4 lines  20:00:00 to 20:00:30" in text
    assert "no silence of 1m 00s or more" in text


def test_a_silence_is_listed_with_its_start_end_and_length(tmp_path):
    record(tmp_path, "kalshi_ws", [0, 5, 5 + 392, 400])
    text, _ = check_raw.report(tmp_path)
    assert "1 silence(s) of 1m 00s or more:" in text
    assert "2026-12-10 20:00:05 to 2026-12-10 20:06:37    6m 32s" in text


def test_the_threshold_decides_what_counts(tmp_path):
    record(tmp_path, "kalshi_ws", [0, 59, 119, 180])      # 59 s, 60 s, 61 s
    assert "2 silence(s)" in check_raw.report(tmp_path, min_gap_s=60)[0]
    assert "no silence of 2m 00s or more" in check_raw.report(tmp_path, min_gap_s=120)[0]


def test_a_silence_across_midnight_is_found_between_two_files(tmp_path):
    # Last message 23:50, next one 00:20 the following day: two files, one silence.
    record(tmp_path, "polymarket_ws", [0], start=datetime(2026, 12, 10, 23, 50, tzinfo=timezone.utc))
    record(tmp_path, "polymarket_ws", [0, 1], start=datetime(2026, 12, 11, 0, 20, tzinfo=timezone.utc))
    text, _ = check_raw.report(tmp_path)
    assert "1 stream(s), 2 file(s)" in text
    assert "2026-12-10 23:50:00 to 2026-12-11 00:20:00   30m 00s" in text


def test_streams_are_kept_apart(tmp_path):
    # Each stream is quiet while the other is busy; neither file alone has a hole.
    record(tmp_path, "kalshi_ws", [0, 10, 20])
    record(tmp_path, "polymarket_ws", [600, 610, 620])
    text, _ = check_raw.report(tmp_path)
    assert "2 stream(s), 2 file(s)" in text
    assert text.count("no silence of") == 2
    assert text.index("kalshi_ws\n") < text.index("polymarket_ws\n")


def test_only_the_longest_are_listed_but_all_are_counted(tmp_path):
    record(tmp_path, "kalshi_ws", [0, 100, 300, 600, 1000])   # silences of 100, 200, 300, 400 s
    text, _ = check_raw.report(tmp_path, top=2)
    assert "4 silence(s) of 1m 00s or more, the 2 longest:" in text
    assert "5m 00s" in text and "6m 40s" in text
    assert "1m 40s" not in text and "3m 20s" not in text


def test_a_line_cut_short_is_reported_and_the_rest_is_still_read(tmp_path):
    record(tmp_path, "kalshi_ws", [0, 1])
    path = tmp_path / "kalshi_ws_2026-12-10.jsonl"
    with path.open("a") as f:
        f.write('{"type": "ticker", "msg": {"pri')        # killed in the middle of a write
    text, found = check_raw.report(tmp_path)
    assert found
    assert "2 lines" in text and "(1 unreadable line(s): line 3)" in text


@pytest.mark.parametrize("line", ['{"no": "timestamp"}', '{"recv_ts": "yesterday"}', "[1, 2]", "42", "not json"])
def test_lines_without_a_usable_recv_ts_are_unreadable_not_a_crash(tmp_path, line):
    (tmp_path / "kalshi_ws_2026-12-10.jsonl").write_text(line + "\n")
    text, _ = check_raw.report(tmp_path)
    assert "0 lines" in text and "(1 unreadable line(s): line 1)" in text


def test_unparsed_frames_are_counted_as_lines_and_pointed_out(tmp_path):
    recorder = Recorder("kalshi_ws", raw_dir=tmp_path)
    recorder.write_frame('{"type": "ticker"}')
    recorder.write_frame("hello, not json")
    recorder.close()
    text, _ = check_raw.report(tmp_path)
    assert "2 lines" in text and "(1 unparsed frame(s))" in text


def test_other_files_in_the_directory_are_ignored(tmp_path):
    record(tmp_path, "kalshi_ws", [0])
    (tmp_path / "notes.jsonl").write_text("{}\n")
    (tmp_path / "kalshi_ws_latest.jsonl").write_text("{}\n")
    (tmp_path / "readme.txt").write_text("hi")
    assert "1 stream(s), 1 file(s)" in check_raw.report(tmp_path)[0]


def test_stream_names_with_underscores_and_the_date_are_split_at_the_last_one(tmp_path):
    assert check_raw.stream_and_date(tmp_path / "polymarket_ws_2026-12-10.jsonl") == ("polymarket_ws", "2026-12-10")
    assert check_raw.stream_and_date(tmp_path / "2026-12-10.jsonl") is None
    assert check_raw.stream_and_date(tmp_path / "kalshi_ws_2026-13-45.jsonl") is None


@pytest.mark.parametrize(
    "seconds, text",
    [(0, "0s"), (59.9, "59s"), (60, "1m 00s"), (392, "6m 32s"), (3600, "1h 00m"), (7500, "2h 05m"), (90000, "25h 00m")],
)
def test_duration(seconds, text):
    assert check_raw.duration(seconds) == text


def test_no_files_exits_non_zero_and_says_what_it_looked_for(tmp_path, capsys):
    with pytest.raises(SystemExit) as excinfo:
        check_raw.main(["--dir", str(tmp_path)])
    assert excinfo.value.code == 1
    assert f"no <stream>_<YYYY-MM-DD>.jsonl files under {tmp_path}" in capsys.readouterr().out


def test_command_line_options_reach_the_report(tmp_path, capsys):
    record(tmp_path, "kalshi_ws", [0, 30, 100, 200])
    check_raw.main(["--dir", str(tmp_path), "--gap", "20", "--top", "1"])     # no SystemExit
    out = capsys.readouterr().out
    assert "3 silence(s) of 20s or more, the 1 longest:" in out
    assert "1m 40s" in out


@pytest.mark.parametrize("args", [["--gap", "0"], ["--gap", "-5"], ["--top", "0"]])
def test_nonsense_options_are_refused(tmp_path, args):
    with pytest.raises(SystemExit) as excinfo:
        check_raw.main(["--dir", str(tmp_path), *args])
    assert excinfo.value.code == 2


def test_without_dir_it_reads_where_the_collector_writes(tmp_path, monkeypatch):
    monkeypatch.setenv("TEMPO_RAW_DIR", str(tmp_path / "elsewhere"))
    assert check_raw.default_dir() == str(tmp_path / "elsewhere")
    monkeypatch.delenv("TEMPO_RAW_DIR")
    monkeypatch.setattr("dotenv.load_dotenv", lambda: None)   # ignore any real .env
    assert check_raw.default_dir() == "data/raw"
