"""cmd_run's send-failure path: loud, never lossy.

A failed send must still record every job emailed:false — P2's requeue
brings them back until delivered — but exit 1 with a ::error:: annotation,
so run-all marks the user FAILED and red CI is the alarm.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from jobhunt import cli
from jobhunt.store import Store


def _ns(**kw):
    base = {"config": "config.yaml", "mock": True, "scorer": "keyword",
            "no_draft": False, "send": True, "limit": None}
    base.update(kw)
    return argparse.Namespace(**base)


def _setup(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "config.yaml").write_text("seen_file: seen.json\n")


def test_send_failure_records_retryable_and_exits_red(tmp_path, monkeypatch, capsys):
    _setup(tmp_path, monkeypatch)

    def boom(subject, html_body):
        raise RuntimeError("535 bad username or password")

    monkeypatch.setattr(cli.mailer, "send", boom)

    rc = cli.cmd_run(_ns())  # offline: mock fetch, keyword scorer, --send

    assert rc == 1
    rows = Store(tmp_path / "seen.json").data
    assert rows, "jobs must be recorded even when the send fails"
    assert all(r["emailed"] is False for r in rows.values())  # retryable
    out = capsys.readouterr().out
    assert "::error::" in out  # Actions annotation, renders in the summary


def test_send_success_exits_green(tmp_path, monkeypatch, capsys):
    _setup(tmp_path, monkeypatch)
    sent: list[tuple[str, str]] = []
    monkeypatch.setattr(cli.mailer, "send",
                        lambda subject, html_body: sent.append((subject, html_body)))

    rc = cli.cmd_run(_ns())

    assert rc == 0
    assert sent, "the digest must actually be mailed"
    assert "::error::" not in capsys.readouterr().out
    rows = Store(tmp_path / "seen.json").data
    assert rows and all(r["emailed"] is True for r in rows.values())


def test_no_send_flag_exits_green(tmp_path, monkeypatch):
    """A local dry run without --send is not a failure — the email was
    never attempted, so nothing to alarm on."""
    _setup(tmp_path, monkeypatch)
    monkeypatch.setattr(cli.mailer, "send",
                        lambda *a: (_ for _ in ()).throw(AssertionError("no send expected")))

    rc = cli.cmd_run(_ns(send=False))

    assert rc == 0
    rows = Store(tmp_path / "seen.json").data
    assert rows and all(r["emailed"] is False for r in rows.values())
