import contextlib
import io
import os
import tempfile
import unittest
import sys
from pathlib import Path
from unittest.mock import patch

import allowlist
from github_pointer import GitHubCheckError, QUERY, allowed_actor, inspect_item, read_token
import wake_codex

ACTORS = {"1": "fixture-one", "2": "fixture-two"}


def actor(login="fixture-one", actor_id=1, kind="User"):
    return {"__typename": kind, "login": login, "databaseId": actor_id}


def document(kind="PullRequest", author=None, editor=None):
    return {"data": {"repository": {"nameWithOwner": "skyphusion-labs/fixture",
        "issueOrPullRequest": {"__typename": kind, "number": 191,
            "repository": {"nameWithOwner": "skyphusion-labs/fixture"},
            "author": actor() if author is None else author, "editor": editor}}}}


class GitHubPointerTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.token_file = Path(self.directory.name) / "token"
        self.token_file.write_text("fixture-token\n")
        self.token_file.chmod(0o600)

    def tearDown(self):
        self.directory.cleanup()

    def inspect(self, result):
        return inspect_item("skyphusion-labs/fixture", "191", self.token_file, ACTORS,
                            transport=lambda payload, token: result)

    def test_only_identity_metadata_is_fetched(self):
        self.assertEqual(self.inspect(document()),
                         {"repo": "skyphusion-labs/fixture", "number": "191", "kind": "PullRequest"})
        for word in ("body", "title", "comments", "reviews", "reviewThreads", "diffHunk"):
            self.assertNotIn(word, QUERY)

    def test_unlisted_or_spoofed_actor_never_authorizes(self):
        for user in (actor("outsider", 3), actor("fixture-one", 3), actor("fixture-one", 1, "Bot"), {}):
            with self.subTest(user=user):
                self.assertIsNone(self.inspect(document(author=user)))
        self.assertIsNone(self.inspect(document(editor=actor("outsider", 3))))

    def test_unconfirmed_pointer_is_a_skip(self):
        for result in ({"data": {"repository": None}},
                       {"data": {"repository": {"nameWithOwner": "skyphusion-labs/fixture",
                                                   "issueOrPullRequest": None}}},
                       {"data": {"repository": None},
                        "errors": [{"type": "NOT_FOUND", "path": ["repository"]}]},
                       document(kind="Commit")):
            with self.subTest(result=result):
                self.assertIsNone(self.inspect(result))
        wrong = document()
        wrong["data"]["repository"]["nameWithOwner"] = "skyphusion-labs/Other"
        self.assertIsNone(self.inspect(wrong))

    def test_measurement_errors_stop(self):
        for result in ({"errors": [{"type": "FORBIDDEN"}]},
                       {"errors": [{"type": "RATE_LIMITED"}]},
                       {"errors": [{"type": "NOT_FOUND"}, {"type": "FORBIDDEN"}]},
                       {"errors": "NOT_FOUND"},
                       {"data": []}, {}, []):
            with self.subTest(result=result), self.assertRaises(GitHubCheckError):
                self.inspect(result)
        with self.assertRaises(GitHubCheckError):
            inspect_item("skyphusion-labs/fixture", "191", self.token_file, ACTORS,
                         transport=lambda *_: (_ for _ in ()).throw(TimeoutError()))

    def test_actor_needs_a_listed_id_and_a_string_login(self):
        roster = {"1": "fixture-one", "3": None, "4": "", "5": 7}
        self.assertTrue(allowed_actor(actor(), roster))
        loginless = {"__typename": "User", "databaseId": 999}
        for user in (actor(None, 999), loginless, actor("fixture-one", 999), actor(None, 3),
                     actor("", 4), actor(7, 5), actor("fixture-one", "1")):
            with self.subTest(user=user):
                self.assertFalse(allowed_actor(user, roster))

    def test_listed_id_with_another_login_is_refused(self):
        self.assertFalse(allowed_actor(actor("fixture-two", 1), ACTORS))
        self.assertIsNone(self.inspect(document(author=actor("renamed", 1))))
        self.assertIsNone(self.inspect(document(editor=actor("fixture-two", 1))))

    def test_every_skip_logs_one_fixed_code(self):
        other = document()
        other["data"]["repository"]["nameWithOwner"] = "skyphusion-labs/other"
        for code, result in (("item-not-visible", {"data": {"repository": None}}),
                             ("item-not-visible", {"errors": [{"type": "NOT_FOUND"}]}),
                             ("item-mismatch", other),
                             ("item-mismatch", document(kind="Commit")),
                             ("actor-not-listed", document(author=actor("outsider", 3)))):
            stderr = io.StringIO()
            with self.subTest(code=code), contextlib.redirect_stderr(stderr):
                self.assertIsNone(self.inspect(result))
                self.assertEqual(stderr.getvalue(), f"crew-bus wake skip: {code}\n")

    def test_private_readers_refuse_a_symlink(self):
        link = Path(self.directory.name) / "token-link"
        link.symlink_to(self.token_file)
        with self.assertRaises(GitHubCheckError):
            read_token(link)
        roster = Path(self.directory.name) / "allowlist.json"
        roster.write_text('{"actors":{"1":"fixture"},"senders":["fixture"]}')
        roster.chmod(0o600)
        self.assertTrue(allowlist.load_allowlist(roster))
        roster_link = Path(self.directory.name) / "allowlist-link.json"
        roster_link.symlink_to(roster)
        with self.assertRaises(allowlist.AllowlistError):
            allowlist.load_allowlist(roster_link)

    def test_private_readers_check_the_open_descriptor(self):
        """A safe file put at the path after the open must not vouch for the opened one."""
        real_open = os.open
        root = Path(self.directory.name)
        for target, content, read, error in (
                (self.token_file, "fixture-token\n", read_token, GitHubCheckError),
                (root / "allowlist.json", '{"actors":{"1":"fixture"},"senders":["fixture"]}',
                 allowlist.load_allowlist, allowlist.AllowlistError)):
            target.write_text(content)
            target.chmod(0o644)
            safe = root / "safe"
            safe.write_text(content)
            safe.chmod(0o600)

            def swap(path, flags, *args, **kwargs):
                fd = real_open(path, flags, *args, **kwargs)
                safe.replace(target)
                return fd

            with self.subTest(target=target.name), patch("allowlist.os.open", swap), \
                    self.assertRaises(error):
                read(target)

    def test_token_file_is_private(self):
        self.assertEqual(read_token(self.token_file), "fixture-token")
        self.token_file.chmod(0o644)
        with self.assertRaises(GitHubCheckError):
            read_token(self.token_file)

    def test_missing_empty_loose_or_malformed_allowlist_stops_before_github(self):
        roster = Path(self.directory.name) / "allowlist.json"
        link = Path(self.directory.name) / "link.json"
        cases = ((None, None), ('{"actors":{},"senders":["fixture"]}', 0o600),
                 ('{"actors":{"1":2},"senders":["fixture"]}', 0o600),
                 ('{"actors":{"1":"fixture"},"senders":["fixture"]}', 0o644))
        for content, mode in cases:
            with self.subTest(content=content, mode=mode):
                roster.unlink(missing_ok=True)
                if content is not None:
                    roster.write_text(content)
                    roster.chmod(mode)
                argv = ["wake_codex", "--consumer", "fixture", "--db", "missing-db",
                        "--state", "missing-state", "--repo", "missing-repo",
                        "--codex-home", "missing-home", "--codex-bin", "/bin/true",
                        "--github-token-file", str(self.token_file),
                        "--allowlist-file", str(roster),
                        "--session", "00000000-0000-0000-0000-000000000001"]
                with patch.object(sys, "argv", argv), patch("wake_codex.inspect_item") as github:
                    self.assertEqual(wake_codex.main(), 75)
                    github.assert_not_called()
        roster.write_text('{"actors":{"1":"fixture"},"senders":["fixture"]}')
        roster.chmod(0o600)
        link.symlink_to(roster)
        argv[argv.index("--allowlist-file") + 1] = str(link)
        with patch.object(sys, "argv", argv), patch("wake_codex.inspect_item") as github:
            self.assertEqual(wake_codex.main(), 75)
            github.assert_not_called()


if __name__ == "__main__":
    unittest.main()
