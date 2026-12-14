"""Write the total of pushed lines across own and organization repositories into stats.svg."""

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


CARD = """<svg xmlns="http://www.w3.org/2000/svg" width="480" height="150" viewBox="0 0 480 150">
<style>
  svg {{ font-family: -apple-system, "Segoe UI", Helvetica, Arial, sans-serif; }}
  .card {{ fill: #ffffff; stroke: #d0d7de; }}
  .muted {{ fill: #59636e; font-size: 13px; }}
  .number {{ font-size: 30px; font-weight: 700; }}
  .added {{ fill: #1a7f37; }}
  .removed {{ fill: #cf222e; }}
  @media (prefers-color-scheme: dark) {{
    .card {{ fill: #0d1117; stroke: #30363d; }}
    .muted {{ fill: #9198a1; }}
    .added {{ fill: #3fb950; }}
    .removed {{ fill: #f85149; }}
  }}
</style>
<rect class="card" x="0.5" y="0.5" width="479" height="149" rx="10"/>
<text class="muted" x="24" y="32">Lines of code pushed</text>
<text class="number added" x="24" y="76">+{added:,}</text>
<text class="number removed" x="456" y="76" text-anchor="end">−{removed:,}</text>
<rect class="added" x="24" y="94" width="{added_width}" height="10" rx="3"/>
<rect class="removed" x="{removed_x}" y="94" width="{removed_width}" height="10" rx="3"/>
<text class="muted" x="24" y="131">{commits:,} commits</text>
</svg>
"""


def render_card(added: int, removed: int, commits: int) -> str:
    bar_width, gap = 432, 3
    added_width = round((bar_width - gap) * added / max(added + removed, 1))
    return CARD.format(
        added=added,
        removed=removed,
        commits=commits,
        added_width=added_width,
        removed_x=24 + added_width + gap,
        removed_width=bar_width - gap - added_width,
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

    pathlib.Path("stats.svg").write_text(render_card(added, removed, len(seen)), "utf-8")


if __name__ == "__main__":
    main()
