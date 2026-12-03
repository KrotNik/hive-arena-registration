#!/usr/bin/env python3
"""Validates teams.json.

Errors (fail the check):
  - the file is not well-formed JSON, or not a list of teams
  - a team has missing, unknown or wrongly typed fields, or an invalid name
  - two teams have the same name
  - the repo of a new or changed team is not an existing, public GitHub repository

Warnings (do not fail the check):
  - the repo of a new or changed team has no tag on its main branch
    (the ladder plays the latest tag on main, unless the team sets "ref")

Network checks only run for teams that are new or changed compared with the
file in $BASE_TEAMS, so that an old entry that went stale does not block
unrelated pull requests.
"""
import json
import os
import re
import sys
import unicodedata
import urllib.error
import urllib.request

FIELDS = {"name": str, "repo": str, "members": list, "ref": str, "dockerfile": str, "context": str}
REQUIRED = {"name", "repo"}
MAX_NAME = 64
REPO_RE = re.compile(r"^https://github\.com/([A-Za-z0-9-]+)/([A-Za-z0-9._-]+?)(?:\.git)?/?$")

failed = False


def annotate(level, msg):
    print(f"::{level} file=teams.json::{msg}")


def error(msg):
    global failed
    failed = True
    annotate("error", msg)


def warning(msg):
    annotate("warning", msg)


def valid_name(name):
    if not name.strip() or len(name.strip()) > MAX_NAME:
        return f"must be 1 to {MAX_NAME} characters"
    for c in name:
        cat = unicodedata.category(c)
        if cat == "Cc" or (cat in ("Cf", "Zl", "Zp") and c != "‍"):
            return "must not contain control or invisible characters"
    return None


def api(path):
    """GET from the GitHub API: (status, json)"""
    req = urllib.request.Request(
        "https://api.github.com" + path,
        headers={"Accept": "application/vnd.github+json", "User-Agent": "registration-check"},
    )
    token = os.environ.get("GITHUB_TOKEN")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, json.load(resp)
    except urllib.error.HTTPError as e:
        return e.code, None


def has_tag_on_main(owner, repo):
    status, tags = api(f"/repos/{owner}/{repo}/tags?per_page=30")
    if status != 200:
        return True  # cannot tell: do not warn
    for tag in tags:
        sha = tag["commit"]["sha"]
        status, cmp = api(f"/repos/{owner}/{repo}/compare/{sha}...main")
        # the tag is on main when its commit is main itself, or behind it
        if status == 200 and cmp["status"] in ("identical", "ahead"):
            return True
    return False


def check_repo(name, team):
    m = REPO_RE.match(team["repo"])
    if not m:
        error(f'team "{name}": repo must be a https://github.com/<owner>/<repo> URL')
        return
    owner, repo = m.groups()
    status, info = api(f"/repos/{owner}/{repo}")
    if status == 404:
        error(f'team "{name}": {team["repo"]} does not exist, or is not public')
        return
    if status != 200:
        error(f'team "{name}": could not check {team["repo"]} (GitHub API status {status})')
        return
    if info.get("private"):
        error(f'team "{name}": {team["repo"]} is not public')
        return
    if "ref" in team:
        return  # a fixed ref is used instead of the latest tag on main
    if not has_tag_on_main(owner, repo):
        warning(f'team "{name}": {team["repo"]} has no tag on main, so the ladder has nothing to play yet. Tag a commit of main to enter.')


def main():
    path = sys.argv[1]
    try:
        with open(path, encoding="utf-8") as f:
            teams = json.load(f)
    except (OSError, ValueError) as e:
        error(f"{path} is not well-formed JSON: {e}")
        return

    if not isinstance(teams, list):
        error("teams.json must be a list of teams")
        return

    try:
        with open(os.environ["BASE_TEAMS"], encoding="utf-8") as f:
            base = json.load(f)
        known = [t for t in base if isinstance(t, dict)]
    except (KeyError, OSError, ValueError):
        known = []

    seen = {}
    for i, team in enumerate(teams):
        where = f"entry {i + 1}"
        if not isinstance(team, dict):
            error(f"{where} is not an object")
            continue
        name = team.get("name")
        if isinstance(name, str) and name.strip():
            where = f'team "{name.strip()}"'

        ok = True
        for field in sorted(REQUIRED - team.keys()):
            error(f'{where}: missing field "{field}"')
            ok = False
        for field, value in team.items():
            if field not in FIELDS:
                error(f'{where}: unknown field "{field}" (allowed: {", ".join(FIELDS)})')
                ok = False
            elif not isinstance(value, FIELDS[field]):
                error(f'{where}: "{field}" must be a {FIELDS[field].__name__}')
                ok = False
        if isinstance(team.get("members"), list) and not all(isinstance(m, str) and m for m in team["members"]):
            error(f'{where}: "members" must be a list of non-empty strings')
            ok = False
        if not ok:
            continue

        problem = valid_name(team["name"])
        if problem:
            error(f'{where}: invalid name, {problem}')
            continue
        key = " ".join(unicodedata.normalize("NFKC", team["name"]).split()).lower()
        if key in seen:
            error(f'{where}: same name as "{seen[key]}" (names are compared ignoring case and spacing)')
            continue
        seen[key] = team["name"].strip()

        if team not in known:
            check_repo(team["name"].strip(), team)


main()
sys.exit(1 if failed else 0)
