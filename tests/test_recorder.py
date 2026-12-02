"""Recorder: raw-plus-recv_ts on disk, date rollover, no double-stamping."""

import json
from datetime import datetime, timezone

import pytest

from tempo.recorder import Recorder


def read_lines(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def test_writes_raw_plus_recv_ts(tmp_path):
    rec = Recorder("teststream", raw_dir=tmp_path)
    recv = datetime(2026, 10, 7, 20, 0, 0, 123000, tzinfo=timezone.utc)
    rec.write({"type": "ticker", "msg": {"price": "0.61"}}, recv=recv)
    rec.close()
    (line,) = read_lines(tmp_path / "teststream_2026-10-07.jsonl")
    assert line["type"] == "ticker" and line["msg"] == {"price": "0.61"}
    assert line["recv_ts"] == "2026-10-07T20:00:00.123+00:00"


def test_date_rollover_opens_new_file(tmp_path):
    rec = Recorder("teststream", raw_dir=tmp_path)
    rec.write({"n": 1}, recv=datetime(2026, 10, 7, 23, 59, 59, tzinfo=timezone.utc))
    rec.write({"n": 2}, recv=datetime(2026, 10, 8, 0, 0, 1, tzinfo=timezone.utc))
    rec.close()
    assert [l["n"] for l in read_lines(tmp_path / "teststream_2026-10-07.jsonl")] == [1]
    assert [l["n"] for l in read_lines(tmp_path / "teststream_2026-10-08.jsonl")] == [2]


def test_appends_across_recorder_restarts(tmp_path):
    recv = datetime(2026, 10, 7, 12, 0, tzinfo=timezone.utc)
    for n in (1, 2):
        rec = Recorder("teststream", raw_dir=tmp_path)
        rec.write({"n": n}, recv=recv)
        rec.close()
    assert [l["n"] for l in read_lines(tmp_path / "teststream_2026-10-07.jsonl")] == [1, 2]


def test_rejects_message_that_already_has_recv_ts(tmp_path):
    rec = Recorder("teststream", raw_dir=tmp_path)
    with pytest.raises(ValueError):
        rec.write({"recv_ts": "imposter"})


def test_write_frame_records_an_object_as_one_line(tmp_path):
    rec = Recorder("teststream", raw_dir=tmp_path)
    assert rec.write_frame('{"type": "ticker"}') == [{"type": "ticker"}]
    rec.close()
    (line,) = read_lines(next(tmp_path.iterdir()))
    assert line["type"] == "ticker" and "recv_ts" in line


def test_write_frame_splits_an_array_into_one_line_per_event(tmp_path):
    rec = Recorder("teststream", raw_dir=tmp_path)
    rec.write_frame('[{"n": 1}, {"n": 2}]')
    rec.close()
    assert [l["n"] for l in read_lines(next(tmp_path.iterdir()))] == [1, 2]


@pytest.mark.parametrize("frame", ["INVALID OPERATION", "", "42", '[{"n": 1}, "stray"]', b"\xff\x00"])
def test_write_frame_keeps_what_it_cannot_parse(tmp_path, caplog, frame):
    rec = Recorder("teststream", raw_dir=tmp_path)
    (written,) = rec.write_frame(frame)
    rec.close()
    (line,) = read_lines(next(tmp_path.iterdir()))
    text = frame.decode(errors="replace") if isinstance(frame, bytes) else frame
    assert written == {"unparsed_frame": text}
    assert line["unparsed_frame"] == text and "recv_ts" in line
    assert "not a JSON object" in caplog.text


@pytest.mark.parametrize(
    "frame",
    ['{"type": "ticker", "recv_ts": 1791380000}', '[{"n": 1}, {"n": 2, "recv_ts": "venue time"}]'],
)
def test_write_frame_keeps_a_message_that_has_its_own_recv_ts(tmp_path, caplog, frame):
    # write() raises for these. From write_frame that would end the session
    # with the frame not recorded (or, for an array, half recorded).
    rec = Recorder("teststream", raw_dir=tmp_path)
    (written,) = rec.write_frame(frame)
    rec.close()
    (line,) = read_lines(next(tmp_path.iterdir()))
    assert written == {"unparsed_frame": frame}
    assert line["unparsed_frame"] == frame            # the venue's text, untouched
    assert line["recv_ts"].startswith("20")           # and our own receipt time
    assert "already has a recv_ts field" in caplog.text


def test_write_frame_writes_nothing_for_an_empty_array(tmp_path):
    rec = Recorder("teststream", raw_dir=tmp_path)
    assert rec.write_frame("[]") == []
    rec.close()
    assert list(tmp_path.iterdir()) == []
