"""cmd_run's send-failure path: loud, never lossy.

A failed send must still record every job emailed:false — P2's requeue
brings them back until delivered — but exit 1 with a ::error:: annotation,
so run-all marks the user FAILED and red CI is the alarm.

Also the empty-day heartbeat (P5): with --send, a run with zero new jobs
still mails the "No new matches today" digest — on by default, per-user
config email_on_empty: false opts out. A failed heartbeat is loud too.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from jobhunt import cli
from jobhunt.mock import fetch_all_mock
from jobhunt.store import Store


def _ns(**kw):
    base = {"config": "config.yaml", "mock": True, "scorer": "keyword",
            "no_draft": False, "send": True, "limit": None}
    base.update(kw)
    return argparse.Namespace(**base)


def _setup(tmp_path, monkeypatch, extra_cfg=""):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "config.yaml").write_text("seen_file: seen.json\n" + extra_cfg)


def _seed_all_delivered(tmp_path):
    """seen.json already holds every mock job as emailed — the next run hits
    the empty branch (nothing new, nothing to requeue)."""
    rows = {j.job_id: {"emailed": True} for j in fetch_all_mock()}
    (tmp_path / "seen.json").write_text(json.dumps(rows))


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


# ------------------------------------------------------------- heartbeat (P5) --
def test_heartbeat_mails_empty_day_by_default(tmp_path, monkeypatch):
    """Zero new jobs + --send still mails the digest: default on, so a
    newly added user gets the heartbeat without touching their config."""
    _setup(tmp_path, monkeypatch)
    _seed_all_delivered(tmp_path)
    sent: list[tuple[str, str]] = []
    monkeypatch.setattr(cli.mailer, "send",
                        lambda subject, html_body: sent.append((subject, html_body)))

    rc = cli.cmd_run(_ns())

    assert rc == 0
    assert len(sent) == 1, "the empty-day heartbeat must be mailed exactly once"
    subject, body = sent[0]
    assert subject.startswith("No new matches today")
    assert "nothing cleared the bar" in body


def test_heartbeat_failure_is_loud(tmp_path, monkeypatch, capsys):
    """A heartbeat that cannot be sent is not a silent green run: same
    ::error:: + rc 1 as a lost full digest (nothing to requeue — there
    were no jobs), so run-all marks the user FAILED."""
    _setup(tmp_path, monkeypatch)
    _seed_all_delivered(tmp_path)

    def boom(subject, html_body):
        raise RuntimeError("535 bad username or password")

    monkeypatch.setattr(cli.mailer, "send", boom)

    rc = cli.cmd_run(_ns())

    assert rc == 1
    out = capsys.readouterr().out
    assert "::error::heartbeat not delivered" in out


def test_heartbeat_opt_out_via_config(tmp_path, monkeypatch, capsys):
    """email_on_empty: false restores mail-only-when-there-are-matches."""
    _setup(tmp_path, monkeypatch, extra_cfg="email_on_empty: false\n")
    _seed_all_delivered(tmp_path)
    monkeypatch.setattr(cli.mailer, "send",
                        lambda *a: (_ for _ in ()).throw(AssertionError("no send expected")))

    rc = cli.cmd_run(_ns())

    assert rc == 0
    assert "heartbeat skipped" in capsys.readouterr().out


def test_heartbeat_not_sent_without_send_flag(tmp_path, monkeypatch):
    """A dry run without --send never mails, empty day or not."""
    _setup(tmp_path, monkeypatch)
    _seed_all_delivered(tmp_path)
    monkeypatch.setattr(cli.mailer, "send",
                        lambda *a: (_ for _ in ()).throw(AssertionError("no send expected")))

    assert cli.cmd_run(_ns(send=False)) == 0
