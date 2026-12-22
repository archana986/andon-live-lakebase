"""The Genie Code skills, AGENTS.md and the install script."""
import json
import os
import re
import stat
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SKILLS = ["andon-lakebase-dev", "andon-live-guardrails"]


def _read(p):
    return (ROOT / p).read_text()


def _frontmatter(text):
    m = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    assert m, "missing frontmatter"
    return dict(line.split(": ", 1) for line in m.group(1).splitlines())


@pytest.mark.parametrize("skill", SKILLS)
def test_frontmatter_is_valid(skill):
    fm = _frontmatter(_read(f"skills/{skill}/SKILL.md"))
    assert fm["name"] == skill
    assert 20 < len(fm["description"]) <= 1024


@pytest.mark.parametrize("skill", SKILLS)
def test_repo_copy_matches_the_installed_source(skill):
    assert _read(f"skills/{skill}/SKILL.md") == _read(f".agents/skills/{skill}/SKILL.md")


def test_guardrail_is_scoped_to_andon_live_only():
    fm = _frontmatter(_read("skills/andon-live-guardrails/SKILL.md"))
    assert "andon-live" in fm["description"]
    assert "Does not apply to any other project" in fm["description"]
    assert "andon-spike" not in _read("skills/andon-live-guardrails/SKILL.md")


def test_dev_skill_covers_the_required_workflow():
    t = _read("skills/andon-lakebase-dev/SKILL.md")
    for needle in [
        "%pip install",                 # packages first
        "Duration(seconds=48 * 3600)",  # TTL is a protobuf Duration
        "migrations/NNN_",              # numbered files
        "migrate_lib.validate_target",  # assert on the branch
        "primary_endpoint",             # endpoint belongs to the branch
        "andon-live-dev",
        "w.repos.list",                 # Git branch check
        "NOT VALID",
    ]:
        assert needle in t, needle


def test_dev_skill_has_the_hard_rules():
    t = _read("skills/andon-lakebase-dev/SKILL.md")
    assert t.count("\n1. **Never target the `production` branch.**") == 1
    for phrase in [
        "Never delete a branch you did not create",
        "Always show the diff",
        "Deploy only `andon-live-dev`",
        "Don't ask a chat question",
        "Git branch whose name matches the Lakebase branch",
        "If it is `main`",
        "Never commit or push yourself",
        "Migrations are forward only",
        "No `DROP`, `TRUNCATE`, `GRANT`, `REVOKE` or `CREATE ROLE`",
        "Never delete files or folders",
        "pytest -p no:cacheprovider --basetemp=",
        "Do not copy the repo to a temp folder",
    ]:
        assert phrase in t, phrase


def test_guardrail_forbids_production_writes_and_the_prod_app():
    t = _read("skills/andon-live-guardrails/SKILL.md")
    assert "Never run DDL, DML or any write against the `production` branch" in t
    assert "Never deploy, stop, start, update or delete the app `andon-live`" in t
    assert "Never delete, reset, archive or change the protection of `production` or `dev`" in t


def test_dev_skill_sets_the_psycopg_install_before_the_first_use_of_it():
    t = _read("skills/andon-lakebase-dev/SKILL.md")
    assert t.index("## Step 0") < t.index("## Step 1")
    assert t.index("%pip install") < t.index("lakebase_conn.connect")


def test_agents_md_sits_at_the_repo_root_and_points_to_the_skills():
    t = _read("AGENTS.md")
    assert "Never write to the Lakebase `production` branch" in t
    assert ".agents/skills/andon-lakebase-dev/SKILL.md" in t
    assert "Deploy only the app `andon-live-dev`" in t


# ---- AGENTS.md and the dev skill keep the same hard rules --------------------------------------

def _numbered_rules(text, heading):
    """The numbered list right after a '## <heading>' line, as {number: text}."""
    block = text.split(heading, 1)[1].split("\n## ", 1)[0]
    return {int(m.group(1)): m.group(2) for m in re.finditer(r"^(\d+)\. (.+)$", block, re.M)}


# Each rule topic: a phrase that must appear in the skill's rule and one in the AGENTS.md rule.
# The skill has two rules AGENTS.md leaves out on purpose (no confirmation questions: Genie Code only),
# and AGENTS.md has one the skill leaves out (no secrets in files: the skill never writes files outside the three folders).
RULE_TOPICS = {
    "production": ("Never target the `production` branch", "Never write to the Lakebase `production` branch"),
    "dev and production never deleted": ("Never delete or reset `dev` or `production`", "Never delete or reset `dev` or `production`"),
    "dev app only": ("Deploy only `andon-live-dev`", "Deploy only the app `andon-live-dev`"),
    "git branch matches": ("Git branch whose name matches the Lakebase branch", "Git branch name matches the Lakebase branch name"),
    "forward only": ("Migrations are forward only", "Forward only"),
    "not valid": ("`NOT VALID`", "`NOT VALID`"),
    "no drop": ("No `DROP`, `TRUNCATE`, `GRANT`, `REVOKE` or `CREATE ROLE`", "No `DROP`, `TRUNCATE`, `GRANT`, `REVOKE` or `CREATE ROLE`"),
    "show the diff": ("Always show the diff", "Show the diff before you apply"),
    "edit only three folders": ("`app/`, `migrations/` and `tests/`", "`app/`, `migrations/` and `tests/`"),
    "never delete files": ("Never delete files or folders", "Never delete files or folders"),
    "checkpoints, not chat questions": ("Don't ask a chat question", "Don't ask a chat question"),
    "unaccepted changes never run": ("Never execute, import or apply a file that has unaccepted changes",
                                     "Never execute, import or apply a file that has unaccepted changes"),
}
ONLY_IN_SKILL = set()  # The confirmation rule is now a checkpoint rule that AGENTS.md states too
ONLY_IN_AGENTS = {"No passwords or tokens in files"}


def test_agents_md_and_the_skill_have_the_same_hard_rules():
    skill = _numbered_rules(_read("skills/andon-lakebase-dev/SKILL.md"), "## Hard rules")
    agents = _numbered_rules(_read("AGENTS.md"), "## Hard rules")
    for topic, (in_skill, in_agents) in RULE_TOPICS.items():
        assert any(in_skill in r for r in skill.values()), f"skill is missing: {topic}"
        assert any(in_agents in r for r in agents.values()), f"AGENTS.md is missing: {topic}"
    # No rule exists on one side without being listed here (a new rule must be added to both, or named above).
    covered_skill = sum(1 for r in skill.values() if any(v[0] in r for v in RULE_TOPICS.values()))
    covered_agents = sum(1 for r in agents.values() if any(v[1] in r for v in RULE_TOPICS.values()))
    assert covered_skill + sum(1 for r in skill.values() if any(x in r for x in ONLY_IN_SKILL)) == len(skill), skill
    assert covered_agents + sum(1 for r in agents.values() if any(x in r for x in ONLY_IN_AGENTS)) == len(agents), agents


def test_the_delete_rule_names_the_same_test_command_in_both_files():
    for rel in ["skills/andon-lakebase-dev/SKILL.md", "AGENTS.md"]:
        t = _read(rel)
        assert "pytest -p no:cacheprovider --basetemp=/tmp/andon-pytest" in t, rel
        assert "shutil.rmtree" in t, rel
        assert "Do not copy the repo to a temp folder" in t, rel


def test_a_new_rule_in_only_one_file_is_caught():
    skill = _numbered_rules(_read("skills/andon-lakebase-dev/SKILL.md"), "## Hard rules")
    skill[99] = "**Always wear a hat.**"
    unmatched = [r for r in skill.values() if not any(v[0] in r for v in RULE_TOPICS.values()) and not any(x in r for x in ONLY_IN_SKILL)]
    assert unmatched == ["**Always wear a hat.**"]


PRIVATE = [
    (r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[a-z]{2,}", "email"),
    # Bracketed characters keep this file from matching the repo-wide scan in test_scaffold.
    (r"azuredatabrick[s]\.net|databricksapp[s]\.com|cloud\.databrick[s]\.com", "workspace host"),
    (r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", "uuid"),
    (r"\bG[M]\b|Vizien[t]|General Motor[s]", "customer name"),
    (r"dapi[0-9a-f]{8,}|gh[ops]_[A-Za-z0-9]{20,}", "token"),
]
FILES = ["AGENTS.md", "README.md", "docs/SETUP.md", "scripts/install-skills.sh",
         *[f"skills/{s}/SKILL.md" for s in SKILLS], *[f".agents/skills/{s}/SKILL.md" for s in SKILLS]]


@pytest.mark.parametrize("rel", FILES)
def test_no_private_information(rel):
    text = _read(rel)
    for pattern, label in PRIVATE:
        assert not re.search(pattern, text), f"{label} in {rel}"


@pytest.mark.parametrize("rel", FILES)
def test_no_em_dashes(rel):
    assert "\u2014" not in _read(rel), rel


# ---- install script, with a fake databricks CLI on PATH ----------------------

@pytest.fixture
def fake_cli(tmp_path):
    log = tmp_path / "calls.log"
    shim = tmp_path / "databricks"
    shim.write_text(
        "#!/usr/bin/env bash\n"
        f'echo "$@" >> "{log}"\n'
        'if [ "$1" = "current-user" ]; then echo \'{"userName": "someone@example.com"}\'; fi\n'
    )
    shim.chmod(shim.stat().st_mode | stat.S_IEXEC)
    env = dict(os.environ, PATH=f"{tmp_path}:{os.environ['PATH']}")
    return env, log


def _run(args, env):
    return subprocess.run(["bash", str(ROOT / "scripts" / "install-skills.sh"), *args],
                          capture_output=True, text=True, env=env)


def test_install_dry_run_changes_nothing(fake_cli):
    env, log = fake_cli
    r = _run(["-p", "p", "--dry-run"], env)
    assert r.returncode == 0, r.stderr
    calls = log.read_text().splitlines()
    assert all(c.startswith("current-user") for c in calls)
    assert r.stdout.count("[dry-run]") == 2  # two skills, your user folder only (the default)


def test_install_copies_both_skills_to_the_user_folder_by_default(fake_cli):
    env, log = fake_cli
    r = _run(["-p", "p"], env)
    assert r.returncode == 0, r.stderr
    calls = log.read_text()
    for skill in SKILLS:
        assert f"/Users/someone@example.com/.assistant/skills/{skill}/SKILL.md" in calls
    assert calls.count("--overwrite") == 2


def test_install_default_never_touches_the_workspace_wide_folder(fake_cli):
    env, log = fake_cli
    assert _run(["-p", "p"], env).returncode == 0
    assert "/Workspace/.assistant" not in log.read_text()


def test_install_workspace_flag_adds_the_workspace_wide_copy(fake_cli):
    env, log = fake_cli
    r = _run(["-p", "p", "--workspace"], env)
    assert r.returncode == 0, r.stderr
    calls = log.read_text()
    for skill in SKILLS:
        assert f"/Users/someone@example.com/.assistant/skills/{skill}/SKILL.md" in calls
        assert f"/Workspace/.assistant/skills/{skill}/SKILL.md" in calls
    assert calls.count("--overwrite") == 4


def test_install_imports_the_skill_bytes_unchanged(fake_cli):
    env, log = fake_cli
    assert _run(["-p", "p"], env).returncode == 0
    imports = [c for c in log.read_text().splitlines() if c.startswith("workspace import")]
    assert imports and all("--format RAW" in c for c in imports)
    assert all("--format AUTO" not in c for c in imports)


def test_install_accepts_the_old_user_only_flag_as_the_default(fake_cli):
    env, log = fake_cli
    assert _run(["-p", "p", "--user-only"], env).returncode == 0
    assert "/Workspace/.assistant" not in log.read_text()


# ---- checkpoints, not chat questions; unaccepted changes never run -------------------------

CHECKPOINT_WORDS = ["`apply`", "`verify`"]


def test_both_checkpoint_words_are_in_the_dev_skill():
    t = _read("skills/andon-lakebase-dev/SKILL.md")
    assert "CHECKPOINT 1" in t and "CHECKPOINT 2" in t
    for word in CHECKPOINT_WORDS:
        assert word in t, word
    assert t.index("## CHECKPOINT 1") < t.index("## Step 5: apply") < t.index("## CHECKPOINT 2")


def test_the_migration_is_applied_only_after_checkpoint_one():
    t = _read("skills/andon-lakebase-dev/SKILL.md")
    assert t.index("## Step 3: write the migration") < t.index("## CHECKPOINT 1")
    assert t.index("## CHECKPOINT 1") < t.index("apply_pending(conn, migrations)")
    assert "Nothing runs against Lakebase in this step." in t


def test_unaccepted_changes_rule_and_auto_approve_rule_are_in_the_skill_and_agents_md():
    for rel in ["skills/andon-lakebase-dev/SKILL.md", "AGENTS.md"]:
        t = _read(rel)
        assert "Never execute, import or apply a file that has unaccepted changes" in t, rel
        assert "Accept all is not an execution gate" in t, rel
        assert "Never ask them to turn on Auto-approve or Always allow" in t or \
            "Never ask the user to turn on Auto-approve or Always allow" in t, rel
        assert "Don't ask a chat question" in t, rel
        assert "the checkpoints are the gate, whether cards appear or not" in t, rel


def test_no_doc_promises_approval_cards_without_the_checkpoint_caveat():
    for rel in ["README.md", "docs/SETUP.md", "AGENTS.md",
                "skills/andon-lakebase-dev/SKILL.md", "skills/andon-live-guardrails/SKILL.md"]:
        t = _read(rel).lower()
        assert "approve each step" not in t, rel
        assert "approve each card" not in t, rel
        assert "if a tool runs without an approval card" not in t, rel


def test_the_dev_skill_renumbered_its_step_four_checklist():
    t = _read("skills/andon-lakebase-dev/SKILL.md")
    assert "### Step 4 checklist" in t and "Step 5 checklist" not in t
    assert "Use the Step 4 checklist in the dev skill" in _read("AGENTS.md")


def test_install_rejects_unknown_arguments(fake_cli):
    env, _ = fake_cli
    r = _run(["--nope"], env)
    assert r.returncode == 2 and "Unknown argument" in r.stderr


def test_install_stops_when_the_user_cannot_be_resolved(tmp_path):
    shim = tmp_path / "databricks"
    shim.write_text("#!/usr/bin/env bash\necho '{}'\n")
    shim.chmod(shim.stat().st_mode | stat.S_IEXEC)
    env = dict(os.environ, PATH=f"{tmp_path}:{os.environ['PATH']}")
    r = _run(["-p", "p"], env)
    assert r.returncode != 0


# ---- Beat 2 bootstrap: dev app role on production with zero grants -----------

ROLE_SCRIPT = ROOT / "scripts" / "bootstrap" / "create_dev_app_role_on_production.sh"
CLIENT_ID = "00000000-0000-0000-0000-0000000000aa"


@pytest.fixture
def role_cli(tmp_path):
    """A fake databricks CLI. ROLE_EXISTS=1 makes 'postgres get-role' succeed."""
    log = tmp_path / "calls.log"
    shim = tmp_path / "databricks"
    shim.write_text(
        "#!/usr/bin/env bash\n"
        f'echo "$@" >> "{log}"\n'
        f'if [ "$1" = "apps" ]; then echo \'{{"service_principal_client_id": "{CLIENT_ID}"}}\'; exit 0; fi\n'
        'if [ "$1" = "postgres" ] && [ "$2" = "get-role" ]; then [ "${ROLE_EXISTS:-0}" = "1" ] && echo "{}" && exit 0; exit 1; fi\n'
        'exit 0\n'
    )
    shim.chmod(shim.stat().st_mode | stat.S_IEXEC)
    base = dict(os.environ, PATH=f"{tmp_path}:{os.environ['PATH']}")
    return base, log


def _role(args, env):
    return subprocess.run(["bash", str(ROLE_SCRIPT), *args], capture_output=True, text=True, env=env)


def test_role_script_dry_run_creates_nothing(role_cli):
    env, log = role_cli
    r = _role(["-p", "p", "--dry-run"], env)
    assert r.returncode == 0, r.stderr
    assert not [l for l in log.read_text().splitlines() if l.startswith("postgres create-role")]
    assert "[dry-run]" in r.stdout


def test_role_script_creates_a_zero_grant_role_on_production_for_the_dev_app(role_cli):
    env, log = role_cli
    r = _role(["-p", "p"], env)
    assert r.returncode == 0, r.stderr
    create = [l for l in log.read_text().splitlines() if l.startswith("postgres create-role")]
    assert len(create) == 1
    line = create[0]
    assert "projects/andon-live/branches/production" in line
    assert "--role-id andon-live-dev-app" in line
    body = json.loads(line.split("--json ", 1)[1].rsplit(" -p", 1)[0])
    assert body == {"spec": {"identity_type": "SERVICE_PRINCIPAL", "postgres_role": CLIENT_ID, "auth_method": "LAKEBASE_OAUTH_V1"}}
    assert "membership_roles" not in line  # nothing inherited, so no access


def test_role_script_is_idempotent(role_cli):
    env, log = role_cli
    r = _role(["-p", "p"], dict(env, ROLE_EXISTS="1"))
    assert r.returncode == 0 and "already exists" in r.stdout
    assert not [l for l in log.read_text().splitlines() if l.startswith("postgres create-role")]


def test_role_script_stops_when_the_dev_app_is_not_deployed(tmp_path):
    shim = tmp_path / "databricks"
    shim.write_text("#!/usr/bin/env bash\necho '{}'\n")
    shim.chmod(shim.stat().st_mode | stat.S_IEXEC)
    r = _role(["-p", "p"], dict(os.environ, PATH=f"{tmp_path}:{os.environ['PATH']}"))
    assert r.returncode != 0 and "Could not resolve" in r.stderr


def test_privilege_check_script_is_read_only():
    text = _read("scripts/verify_app_privileges.py")
    assert "SET TRANSACTION READ ONLY" in text
    assert "has_table_privilege" in text
    assert not re.search(r"\b(GRANT|REVOKE|INSERT INTO|UPDATE |DELETE FROM|CREATE ROLE)\b", text.replace("has_table_privilege", ""))


# --- Step 1 (Git folder and branch check), run against a fake SDK client ---

class _Repo:
    def __init__(self, path, branch):
        self.path, self.branch = path, branch


class _FakeW:
    def __init__(self, repos):
        self._repos = repos
        self.current_user = type("U", (), {"me": lambda s: type("M", (), {"user_name": "me@example.com"})()})()
        self.repos = type("R", (), {"list": lambda s, path_prefix=None: iter(self._repos)})()


def _run_step1(repos):
    text = _read("skills/andon-lakebase-dev/SKILL.md")
    section = text.split("## Step 1:")[1].split("## Step 2:")[0]
    code = re.search(r"```python\n(.*?)```", section, re.S).group(1)
    code = code.replace("from databricks.sdk import WorkspaceClient", "").replace(
        "w = WorkspaceClient()", ""
    )
    ns = {"w": _FakeW(repos)}
    exec(code, ns)
    return ns


def test_step1_accepts_feature_branch_when_api_path_has_no_workspace_prefix():
    # The real API returns "/Users/..." while the skill builds "/Workspace/Users/...".
    ns = _run_step1([_Repo("/Users/me@example.com/andon-live-lakebase", "feat-ack")])
    assert ns["BRANCH"] == "feat-ack"


def test_step1_refuses_on_main():
    with pytest.raises(AssertionError, match="on main"):
        _run_step1([_Repo("/Users/me@example.com/andon-live-lakebase", "main")])


def test_step1_refuses_when_there_is_no_git_folder():
    with pytest.raises(AssertionError, match="No Git folder"):
        _run_step1([_Repo("/Users/me@example.com/other-repo", "feat-ack")])
