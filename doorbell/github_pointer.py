"""Confirm a GitHub item through a fixed, read-only GraphQL projection."""
import json
import re
import sys
import urllib.error
import urllib.request

from allowlist import listed_actor, read_private

API = "https://api.github.com/graphql"
REPO = re.compile(r"skyphusion-labs/([a-z0-9._-]{1,100})\Z")
NUMBER = re.compile(r"[1-9][0-9]{0,6}\Z")
MAX_RESPONSE = 65536

QUERY = """query DoorbellItem($name: String!, $number: Int!) {
  repository(owner: "skyphusion-labs", name: $name) {
    nameWithOwner
    issueOrPullRequest(number: $number) {
      __typename
      ... on Issue { number repository { nameWithOwner }
        author { ...SafeActor } editor { ...SafeActor } }
      ... on PullRequest { number repository { nameWithOwner }
        author { ...SafeActor } editor { ...SafeActor } }
    }
  }
}
fragment SafeActor on Actor { __typename login ... on User { databaseId } }
"""


class GitHubCheckError(RuntimeError):
    """GitHub could not be measured; stop before advancing the cursor."""


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, url):
        return None


def read_token(path):
    try:
        raw = read_private(path)
        token = raw.decode().strip() if raw else ""
        if not token or any(char.isspace() for char in token):
            raise GitHubCheckError("GitHub token file is missing or unsafe")
        return token
    except (OSError, UnicodeError) as exc:
        raise GitHubCheckError("GitHub token file is missing or unsafe") from exc


def graphql(payload, token):
    request = urllib.request.Request(API, data=json.dumps(payload).encode(), method="POST",
                                     headers={"Authorization": f"Bearer {token}",
                                              "Accept": "application/vnd.github+json",
                                              "Content-Type": "application/json",
                                              "User-Agent": "crew-bus-doorbell"})
    try:
        with urllib.request.build_opener(NoRedirect()).open(request, timeout=10) as response:
            if response.status != 200:
                raise GitHubCheckError("GitHub API item check failed")
            raw = response.read(MAX_RESPONSE + 1)
        if len(raw) > MAX_RESPONSE:
            raise GitHubCheckError("GitHub API response is too large")
        return json.loads(raw)
    except (OSError, ValueError, urllib.error.URLError) as exc:
        raise GitHubCheckError("GitHub API item check failed") from exc


def allowed_actor(actor, actors):
    if not isinstance(actor, dict) or actor.get("__typename") != "User":
        return False
    return listed_actor(actors, actor.get("databaseId"), actor.get("login"))


def skip(code):
    """Report a skipped ring by a fixed code. No ring or GitHub text is logged."""
    print(f"crew-bus wake skip: {code}", file=sys.stderr, flush=True)


def inspect_item(repo, number, token_file, actors, transport=graphql):
    """Return a minimal pointer kind, or None when GitHub does not confirm it."""
    if (not isinstance(repo, str) or not (match := REPO.fullmatch(repo)) or
            not isinstance(number, str) or not NUMBER.fullmatch(number)):
        return skip("pointer-invalid")
    token = read_token(token_file)
    try:
        document = transport({"query": QUERY, "variables": {"name": match.group(1),
                                                                "number": int(number)}}, token)
    except GitHubCheckError:
        raise
    except Exception as exc:
        raise GitHubCheckError("GitHub API item check failed") from exc
    if not isinstance(document, dict):
        raise GitHubCheckError("GitHub API item check failed")
    errors = document.get("errors")
    if errors:
        if (isinstance(errors, list) and all(
                isinstance(error, dict) and error.get("type") == "NOT_FOUND"
                for error in errors)):
            return skip("item-not-visible")
        raise GitHubCheckError("GitHub API item check failed")
    data = document.get("data")
    if not isinstance(data, dict):
        raise GitHubCheckError("GitHub API item check failed")
    repository = data.get("repository")
    if repository is None:
        return skip("item-not-visible")
    if not isinstance(repository, dict):
        raise GitHubCheckError("GitHub API item check failed")
    if repository.get("nameWithOwner") != repo:
        return skip("item-mismatch")
    item = repository.get("issueOrPullRequest")
    if item is None:
        return skip("item-not-visible")
    if not isinstance(item, dict):
        raise GitHubCheckError("GitHub API item check failed")
    if (item.get("__typename") not in ("Issue", "PullRequest") or
            item.get("number") != int(number) or
            not isinstance(item.get("repository"), dict) or
            item["repository"].get("nameWithOwner") != repo):
        return skip("item-mismatch")
    if not allowed_actor(item.get("author"), actors) or (item.get("editor") is not None and
                                                       not allowed_actor(item.get("editor"), actors)):
        return skip("actor-not-listed")
    return {"repo": repo, "number": number, "kind": item["__typename"]}
