import tempfile
import unittest
import sys
from pathlib import Path
from unittest.mock import patch

from github_pointer import GitHubCheckError, QUERY, inspect_item, read_token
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
                       {"errors": [{"extensions": {"type": "NOT_FOUND"}}]},
                       document(kind="Commit")):
            with self.subTest(result=result):
                self.assertIsNone(self.inspect(result))
        wrong = document()
        wrong["data"]["repository"]["nameWithOwner"] = "skyphusion-labs/Other"
        self.assertIsNone(self.inspect(wrong))

    def test_measurement_errors_stop(self):
        for result in ({"errors": [{"extensions": {"type": "FORBIDDEN"}}]},
                       {"errors": [{"extensions": {"type": "RATE_LIMITED"}}]},
                       {"data": []}, {}, []):
            with self.subTest(result=result), self.assertRaises(GitHubCheckError):
                self.inspect(result)
        with self.assertRaises(GitHubCheckError):
            inspect_item("skyphusion-labs/fixture", "191", self.token_file, ACTORS,
                         transport=lambda *_: (_ for _ in ()).throw(TimeoutError()))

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
