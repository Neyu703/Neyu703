"""Write the total of pushed lines across own and organization repositories into README.md."""

import os
import pathlib
import re
import subprocess
import tempfile

EXCLUDED = re.compile(
    r"(^|/)(pnpm-lock\.yaml|package-lock\.json|yarn\.lock|poetry\.lock|uv\.lock|composer\.lock)$"
    r"|(^|/)(node_modules|vendor|dist|build|__pycache__)/"
    r"|\.(min\.js|min\.css|map|res|dproj|dfm|fmx|svg|json|csv|xml|lock)$",
    re.IGNORECASE,
)


def run(*command: str, token: str) -> str:
    # Output is captured on purpose: logs of a public repo must not show private repo names.
    environment = {**os.environ, "GH_TOKEN": token}
    result = subprocess.run(command, env=environment, capture_output=True, encoding="utf-8", errors="replace")
    if result.returncode != 0:
        raise SystemExit(f"{command[0]} failed with exit code {result.returncode}")
    return result.stdout


def required(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise SystemExit(f"{name} is missing")
    return value


def list_repositories(endpoint: str, token: str) -> list[tuple[str, str]]:
    names = run("gh", "api", "--paginate", endpoint, "--jq", ".[] | select(.fork | not) | .full_name", token=token)
    return [(name, token) for name in names.split()]


def main() -> None:
    own_token = required("GH_TOKEN")
    repositories = list_repositories("user/repos?affiliation=owner&per_page=100", own_token)
    repositories += list_repositories(f"orgs/{required('ORG_NAME')}/repos?per_page=100", required("ORG_TOKEN"))
    seen: set[str] = set()
    added = removed = 0
    with tempfile.TemporaryDirectory() as root:
        for index, (name, token) in enumerate(repositories):
            target = f"{root}/{index}"
            run("gh", "repo", "clone", name, target, "--", "--bare", "--quiet", token=token)
            log = run(
                "git", "-C", target, "log", "--all", "--no-merges",
                "--author=Neyu703", "--numstat", "--format=@%H",
                token=token,
            )
            counted = False
            for line in log.splitlines():
                if line.startswith("@"):
                    counted = line not in seen
                    seen.add(line)
                    continue
                parts = line.split("\t")
                if counted and len(parts) == 3 and parts[0] != "-" and not EXCLUDED.search(parts[2]):
                    added += int(parts[0])
                    removed += int(parts[1])

    readme = pathlib.Path("README.md")
    text = f"<!--stats-->\n**+{added:,} / −{removed:,}** lines in {len(seen):,} commits\n<!--/stats-->"
    updated = re.sub(r"<!--stats-->.*?<!--/stats-->", text, readme.read_text("utf-8"), flags=re.DOTALL)
    readme.write_text(updated, "utf-8")


main()
