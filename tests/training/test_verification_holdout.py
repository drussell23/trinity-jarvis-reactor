"""Verification tasks are never trained on.

The verifier picks its tasks before the run and lists them in
``REACTOR_GRPO_HOLDOUT_PATH``; the one reader every training path uses
(preflight, dataset, runner) drops them. Report item #8: the tasks that
judged an adapter used to be drawn from the rows it trained on.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from reactor_core.training import grpo_pipeline as gp
from tests.training.test_grpo_pipeline_ingest import _corpus, _row


def _holdout(tmp_path: Path, **lists) -> Path:
    p = tmp_path / "holdout.json"
    p.write_text(json.dumps(lists), encoding="utf-8")
    return p


def test_a_held_out_op_loses_every_row(tmp_path, monkeypatch):
    d = _corpus(tmp_path, [_row("op-1", 0, "a=1\n", kind="primary", h="h1"),
                           _row("op-1", 1, "a=2\n", kind="sibling", h="h2"),
                           _row("op-2", 0, "b=1\n", kind="primary", h="h3")])
    monkeypatch.setenv("REACTOR_GRPO_HOLDOUT_PATH", str(_holdout(tmp_path, op_ids=["op-1"])))
    assert [r["metadata"]["op_id"] for r in gp.iter_trajectory_rows(d)] == ["op-2"]


def test_a_held_out_prompt_is_dropped_whatever_its_op(tmp_path, monkeypatch):
    d = _corpus(tmp_path, [_row("op-1", 0, "a=1\n", kind="primary", h="h1"),
                           _row("op-2", 0, "b=1\n", kind="primary", h="h2")])
    digest = hashlib.sha256(b"prompt for op-2").hexdigest()
    monkeypatch.setenv("REACTOR_GRPO_HOLDOUT_PATH", str(_holdout(tmp_path, prompt_sha256=[digest])))
    assert [r["metadata"]["op_id"] for r in gp.iter_trajectory_rows(d)] == ["op-1"]


def test_no_holdout_means_nothing_is_dropped(tmp_path, monkeypatch):
    monkeypatch.delenv("REACTOR_GRPO_HOLDOUT_PATH", raising=False)
    d = _corpus(tmp_path, [_row("op-1", 0, "a=1\n", kind="primary", h="h1")])
    assert len(list(gp.iter_trajectory_rows(d))) == 1


def test_a_named_but_unreadable_holdout_stops_training(tmp_path, monkeypatch):
    d = _corpus(tmp_path, [_row("op-1", 0, "a=1\n", kind="primary", h="h1")])
    monkeypatch.setenv("REACTOR_GRPO_HOLDOUT_PATH", str(tmp_path / "missing.json"))
    with pytest.raises(OSError):
        list(gp.iter_trajectory_rows(d))
