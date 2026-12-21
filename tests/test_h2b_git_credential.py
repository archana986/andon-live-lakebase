"""H2b: the reset can clone the Git folder with a chosen workspace Git credential (GIT_CREDENTIAL_ID).

Unset means the workspace default, so the existing EMU Git folder keeps working unchanged.
"""
import importlib.util
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from andon_lakebase import reset_lib  # noqa: E402


def _load_reset_demo():
    spec = importlib.util.spec_from_file_location("reset_demo", ROOT / "scripts" / "reset_demo.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


# ---- parsing ---------------------------------------------------------------------------

@pytest.mark.parametrize("value", [None, "", "   "])
def test_unset_or_blank_credential_keeps_the_workspace_default(value):
    assert reset_lib.git_credential_kwargs(value) == {}


def test_numeric_credential_id_is_passed_as_an_integer():
    assert reset_lib.git_credential_kwargs("1234567") == {"git_credential_id": 1234567}


def test_surrounding_spaces_are_ignored():
    assert reset_lib.git_credential_kwargs(" 12 ") == {"git_credential_id": 12}


@pytest.mark.parametrize("bad", ["andon-live-public", "12; rm -rf", "12.5", "-3"])
def test_a_name_or_odd_value_is_refused_before_any_api_call(bad):
    with pytest.raises(ValueError) as err:
        reset_lib.git_credential_kwargs(bad)
    assert "numeric credential id" in str(err.value)


# ---- the clone call ----------------------------------------------------------------------

def _ctx_with_no_existing_folder(rd):
    ctx = rd.Ctx.__new__(rd.Ctx)
    ctx.profile, ctx.me = "p", "someone@example.com"
    ctx.w = MagicMock()
    ctx.find_git_folder = lambda: None  # nothing to delete, so the clone path runs
    ctx.w.repos.create.return_value = MagicMock(id=99)
    ctx.w.workspace.get_status.return_value = MagicMock(object_id=1)
    return ctx


def test_reclone_passes_the_chosen_credential_to_repos_create(monkeypatch):
    rd = _load_reset_demo()
    monkeypatch.setattr(rd, "origin_repo_url", lambda: "https://github.com/example-owner/andon-live-lakebase")
    monkeypatch.setenv("GIT_CREDENTIAL_ID", "1234567")
    monkeypatch.setenv("BUNDLE_VAR_catalog", "test_catalog")  # the reclone writes the bundle overrides (H3 item 1)
    ctx = _ctx_with_no_existing_folder(rd)
    rd.fix_git_folder_reclone(ctx)
    kwargs = ctx.w.repos.create.call_args.kwargs
    assert kwargs["git_credential_id"] == 1234567
    assert kwargs["url"] == "https://github.com/example-owner/andon-live-lakebase"


def test_reclone_without_the_variable_uses_the_workspace_default(monkeypatch):
    rd = _load_reset_demo()
    monkeypatch.setattr(rd, "origin_repo_url", lambda: "https://github.com/example-owner/andon-live-lakebase")
    monkeypatch.delenv("GIT_CREDENTIAL_ID", raising=False)
    monkeypatch.setenv("BUNDLE_VAR_catalog", "test_catalog")  # the reclone writes the bundle overrides (H3 item 1)
    ctx = _ctx_with_no_existing_folder(rd)
    rd.fix_git_folder_reclone(ctx)
    assert "git_credential_id" not in ctx.w.repos.create.call_args.kwargs
