import json
import threading

import pytest

from hr_steward.runtime.trace import (
    TraceCorruptError,
    TraceWriteError,
    TraceWriter,
    read_trace,
)

RUN_ID = "run-20261128-0001"


@pytest.fixture
def trace_path(tmp_path):
    return tmp_path / f"{RUN_ID}.jsonl"


@pytest.fixture
def writer(trace_path):
    w = TraceWriter.create(trace_path, RUN_ID)
    yield w
    w.close()


def lines(path):
    return path.read_bytes().split(b"\n")


def test_each_record_is_one_json_line_starting_with_the_head_fields(writer, trace_path):
    writer.append({"type": "control", "control": "arming"})
    writer.append({"type": "call", "call_id": "c-0001", "state": "proposed"})

    raw = lines(trace_path)
    assert raw[-1] == b"", "the file must end with a newline"
    records = [json.loads(line) for line in raw[:-1]]
    assert len(records) == 2
    for seq, record in enumerate(records, start=1):
        assert list(record)[:4] == ["run_id", "seq", "type", "ts"]
        assert record["run_id"] == RUN_ID
        assert record["seq"] == seq
        assert record["ts"].endswith("Z")


def test_fields_set_to_none_are_left_out(writer, trace_path):
    writer.append({"type": "call", "call_id": "c-0001", "state": "proposed", "route": None})
    record = json.loads(lines(trace_path)[0])
    assert "route" not in record


def test_caller_cannot_set_seq_or_run_id(writer, trace_path):
    writer.append({"type": "call", "seq": 99, "run_id": "run-x", "call_id": "c-0001"})
    record = json.loads(lines(trace_path)[0])
    assert (record["seq"], record["run_id"]) == (1, RUN_ID)


def test_seq_never_skips_or_repeats_with_many_threads(writer, trace_path):
    threads_n, per_thread = 8, 200

    def work(n):
        for i in range(per_thread):
            writer.append({"type": "control", "control": "test", "thread": n, "i": i})

    threads = [threading.Thread(target=work, args=(n,)) for n in range(threads_n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    records = read_trace(trace_path).records
    assert [r["seq"] for r in records] == list(range(1, threads_n * per_thread + 1))


def test_record_without_type_is_rejected_and_uses_no_seq(writer, trace_path):
    with pytest.raises(ValueError):
        writer.append({"call_id": "c-0001"})
    assert writer.append({"type": "control", "control": "x"})["seq"] == 1


def test_fsync_runs_only_when_asked(writer, monkeypatch):
    calls = []
    monkeypatch.setattr(writer, "_fsync", lambda: calls.append(writer.next_seq - 1))
    writer.append({"type": "call", "state": "proposed"})
    writer.append({"type": "call", "state": "started"}, fsync=True)
    writer.append({"type": "call", "state": "completed"})
    assert calls == [2]


def test_failed_write_breaks_the_writer(writer, trace_path, monkeypatch):
    writer.append({"type": "control", "control": "arming"})

    def fail(_data):
        raise OSError("disk full")

    monkeypatch.setattr(writer, "_write_all", fail)
    with pytest.raises(TraceWriteError):
        writer.append({"type": "call", "state": "proposed"})
    monkeypatch.undo()

    with pytest.raises(TraceWriteError):
        writer.append({"type": "call", "state": "proposed"})
    assert len(read_trace(trace_path).records) == 1


def test_failed_fsync_breaks_the_writer(writer, monkeypatch):
    def fail():
        raise OSError("io error")

    monkeypatch.setattr(writer, "_fsync", fail)
    with pytest.raises(TraceWriteError):
        writer.append({"type": "call", "state": "started"}, fsync=True)
    assert writer.broken


def test_a_new_trace_never_reuses_an_existing_file(trace_path):
    trace_path.write_bytes(b"")
    with pytest.raises(FileExistsError):
        TraceWriter.create(trace_path, RUN_ID)


def test_reopen_continues_the_seq(writer, trace_path):
    writer.append({"type": "control", "control": "arming"})
    writer.close()
    again = TraceWriter.reopen(trace_path, RUN_ID, next_seq=2)
    again.append({"type": "control", "control": "run_summary"})
    again.close()
    assert [r["seq"] for r in read_trace(trace_path).records] == [1, 2]


def test_reader_ignores_a_torn_last_line(writer, trace_path):
    writer.append({"type": "control", "control": "arming"})
    writer.append({"type": "call", "call_id": "c-0001", "state": "started"})
    whole = trace_path.stat().st_size
    fragment = b'{"run_id":"run-20261128-0001","seq":3,"type":"ca'
    with trace_path.open("ab") as f:
        f.write(fragment)

    contents = read_trace(trace_path)
    assert [r["seq"] for r in contents.records] == [1, 2]
    assert contents.valid_bytes == whole
    assert contents.torn_bytes == len(fragment)


def test_reader_treats_a_complete_object_without_newline_as_torn(trace_path):
    trace_path.write_bytes(b'{"seq":1,"type":"control"}\n{"seq":2,"type":"control"}')
    contents = read_trace(trace_path)
    assert [r["seq"] for r in contents.records] == [1]
    assert contents.torn_bytes > 0


def test_reader_raises_on_a_bad_line_in_the_middle(trace_path):
    trace_path.write_bytes(b'{"seq":1,"type":"control"}\nnot json\n{"seq":3,"type":"control"}\n')
    with pytest.raises(TraceCorruptError, match="line 2"):
        read_trace(trace_path)


def test_reader_handles_an_empty_file(trace_path):
    trace_path.write_bytes(b"")
    contents = read_trace(trace_path)
    assert (contents.records, contents.valid_bytes, contents.torn_bytes) == ([], 0, 0)
