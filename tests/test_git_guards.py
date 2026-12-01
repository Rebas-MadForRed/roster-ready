"""Exercise guard entry points without executing any commit, push, or GitHub mutation."""

import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HOOK = ROOT / ".claude/hooks/guard-main.py"
WORKFLOW = ROOT / ".github/workflows/main-guard.yml"


class ClaudeGuardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cwd = Path(self.tmp.name)
        for branch in ("main", "feature"):
            subprocess.run(
                ["git", "init", "--quiet", "--initial-branch", branch, str(self.cwd / branch)],
                check=True,
            )

    def check_command(self, command, expected, branch="feature"):
        result = subprocess.run(
            [sys.executable, str(HOOK)],
            input=json.dumps({"cwd": str(self.cwd / branch), "tool_input": {"command": command}}),
            text=True,
            capture_output=True,
        )
        self.assertEqual(result.returncode, expected, (command, result.stderr))

    def test_global_options_preserve_force_check(self):
        for options in ("-C .", "-c advice.pushUpdateRejected=false", "--no-pager -C ."):
            with self.subTest(options=options):
                self.check_command(f"git {options} push --force origin feature", 2)

    def test_global_options_use_target_repository(self):
        self.check_command("git -C ../main commit -m test", 2)
        self.check_command("git -C ../main push origin", 2)
        self.check_command("git -C ../feature commit -m test", 0, branch="main")
        self.check_command("git -C .. -C main commit -m test", 2)
        self.check_command("git --git-dir=../main/.git commit -m test", 2)

    def test_force_refspecs_are_blocked(self):
        for command in (
            "git push origin +HEAD:feature",
            'git push origin "+HEAD:feature"',
            "git push origin feature +HEAD:other",
            "git -C . push origin +HEAD:feature",
        ):
            with self.subTest(command=command):
                self.check_command(command, 2)

    def test_safe_feature_commands_remain_allowed(self):
        for command in (
            "git commit -m test",
            'git commit -m "fix: handle separators; keep quotes intact"',
            "git push -u origin feature",
            "git push --force-with-lease origin feature",
            "git -C . push --force-with-lease origin feature",
            "git -c advice.pushUpdateRejected=false push origin feature",
        ):
            with self.subTest(command=command):
                self.check_command(command, 0)

    def test_compound_commands_keep_checks(self):
        for separator in ("&&", ";", "\n", "||", "|"):
            with self.subTest(separator=separator):
                self.check_command(
                    f"git status {separator} git -C . push --force origin feature", 2
                )

    def test_heredoc_bodies_are_data(self):
        allowed = (
            "git commit -F - <<'EOF'\nfix: reject git push --all and git push --mirror\nEOF",
            "cat > notes.md <<EOF\ngit push origin main\nit's fine\nEOF",
            'cat <<"EOF"\ngit push --force origin feature\nEOF',
            "git commit -F - <<-EOF\n\tgit push --force\n\tEOF",
            "cat <<A <<B\ngit push --all\nA\ngit push --mirror\nB",
        )
        for command in allowed:
            with self.subTest(command=command):
                self.check_command(command, 0)
        blocked = (
            "cat > f <<'EOF'\ntext\nEOF\ngit push --mirror origin",
            "cat <<EOF && git push --force origin feature\nbody\nEOF",
            'git commit -F - <<< "msg" && git push --all',
        )
        for command in blocked:
            with self.subTest(command=command):
                self.check_command(command, 2)
        self.check_command("cat <<EOF\nbody\nEOF\ngit commit -m x", 2, branch="main")

    def test_literal_heredoc_markers_do_not_hide_commands(self):
        for prefix in (
            'echo "<<EOF"',
            "echo '<<EOF'",
            r"echo \<\<EOF",
            "echo text # <<EOF",
            'printf "%s\\n" "literal\n<<EOF\ntext"',
        ):
            with self.subTest(prefix=prefix):
                self.check_command(f"{prefix}\ngit push --force origin feature", 2)
                self.check_command(f"{prefix}\ngit commit -m test", 2, branch="main")
                self.check_command(f"{prefix}\ngit push --force-with-lease origin feature", 0)

    def test_literal_markers_and_real_heredocs_can_coexist(self):
        command = "echo '<<FAKE'; cat <<'REAL'\ngit push --force origin feature\nREAL"
        self.check_command(command, 0)
        self.check_command(f"{command}\ngit push --force origin feature", 2)

    def test_existing_main_and_force_restrictions(self):
        self.check_command("git commit -m test", 2, branch="main")
        self.check_command("git push origin", 2, branch="main")
        for command in (
            "git push origin HEAD:main",
            'git push origin "HEAD:main"',
            "git push --force origin feature",
            "git push -f origin feature",
            "git push --all origin",
            "git push --branches origin",
            "git push --mirror origin",
            "git -C . push --mirror",
            "git push origin --delete main",
        ):
            with self.subTest(command=command):
                self.check_command(command, 2)


class MainWorkflowTests(unittest.TestCase):
    def run_workflow(self, prs, *, forced=False):
        with tempfile.TemporaryDirectory() as tmp:
            cwd = Path(tmp)
            (cwd / "event.json").write_text(json.dumps({"commits": [{"id": "test-sha"}]}))
            (cwd / "prs.json").write_text(json.dumps(prs))
            gh = cwd / "gh"
            gh.write_text(
                '#!/bin/sh\ncase "$1" in\n'
                'api) cat "$FIXTURE_DIR/prs.json" ;;\n'
                'issue) touch "$FIXTURE_DIR/issue-created" ;;\n'
                "*) exit 99 ;;\nesac\n",
                newline="\n",
            )
            gh.chmod(0o755)
            sleep = cwd / "sleep"
            sleep.write_text("#!/bin/sh\nexit 0\n", newline="\n")
            sleep.chmod(0o755)
            script = textwrap.dedent(
                WORKFLOW.read_text(encoding="utf-8").split("        run: |\n", 1)[1]
            )
            # Use the test interpreter and local stubs on both Windows and POSIX.
            # A poison jq function proves the workflow no longer needs that binary.
            script = (
                'python() { "$GUARD_TEST_PYTHON" "$@"; }\n'
                'gh() { /bin/sh ./gh "$@"; }\n'
                'sleep() { /bin/sh ./sleep "$@"; }\n'
                'jq() { echo "unexpected jq dependency" >&2; return 99; }\n' + script
            )
            result = subprocess.run(
                ["bash", "-e", "-o", "pipefail", "-c", script],
                cwd=cwd,
                env={
                    **os.environ,
                    "PATH": f"{cwd}{os.pathsep}{os.environ['PATH']}",
                    "FIXTURE_DIR": str(cwd),
                    "GITHUB_EVENT_PATH": str(cwd / "event.json"),
                    "REPO": "Rebas-MadForRed/roster-ready",
                    "PUSHER": "test-user",
                    "FORCED": str(forced).lower(),
                    "COMPARE": "https://example.invalid/compare",
                    "GH_TOKEN": "test-token",
                    "GUARD_TEST_PYTHON": sys.executable,
                },
                encoding="utf-8",
                capture_output=True,
                timeout=30,
            )
            return result, (cwd / "issue-created").exists()

    @staticmethod
    def pr(*, base="main", repo="Rebas-MadForRed/roster-ready", merged=True):
        return {
            "number": 2,
            "merged_at": "2026-11-21T00:00:00Z" if merged else None,
            "base": {"ref": base, "repo": {"full_name": repo}},
        }

    def test_merged_pr_to_this_main_passes(self):
        result, issue = self.run_workflow([self.pr()])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(issue)

    def test_unapproved_commits_open_issue(self):
        for prs in (
            [],
            [self.pr(merged=False)],
            [self.pr(base="integration")],
            [self.pr(repo="other/roster-ready")],
        ):
            with self.subTest(prs=prs):
                result, issue = self.run_workflow(prs)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertTrue(issue)

    def test_force_push_still_opens_issue_for_merged_pr(self):
        result, issue = self.run_workflow([self.pr()], forced=True)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertTrue(issue)


if __name__ == "__main__":
    unittest.main()
