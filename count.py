"""Write the pushed lines per period across own and organization repositories into stats.svg."""

import dataclasses
import math
import os
import pathlib
import re
import subprocess
import tempfile
import time

EXCLUDED = re.compile(
    r"(^|/)(pnpm-lock\.yaml|package-lock\.json|yarn\.lock|poetry\.lock|uv\.lock|composer\.lock)$"
    r"|(^|/)(node_modules|vendor|dist|build|__pycache__)/"
    r"|\.(min\.js|min\.css|map|res|dproj|dfm|fmx|svg|json|csv|xml|lock)$",
    re.IGNORECASE,
)


# Label, days, font size and bar height, ordered by size and relevance.
PERIODS = (("Last 7 days", 7, 30, 10), ("Last 30 days", 30, 22, 7), ("Last 12 months", 365, 17, 5), ("All time", math.inf, 17, 5))

CARD = """<svg xmlns="http://www.w3.org/2000/svg" width="480" height="{height}" viewBox="0 0 480 {height}">
<style>
  svg {{ font-family: -apple-system, "Segoe UI", Helvetica, Arial, sans-serif; }}
  .card {{ fill: #ffffff; stroke: #d0d7de; }}
  .muted {{ fill: #59636e; font-size: 13px; }}
  .number {{ font-weight: 700; }}
  .added {{ fill: #1a7f37; }}
  .removed {{ fill: #cf222e; }}
  @media (prefers-color-scheme: dark) {{
    .card {{ fill: #0d1117; stroke: #30363d; }}
    .muted {{ fill: #9198a1; }}
    .added {{ fill: #3fb950; }}
    .removed {{ fill: #f85149; }}
  }}
</style>
<rect class="card" x="0.5" y="0.5" width="479" height="{border}" rx="10"/>
{rows}
</svg>
"""

ROW = """<text class="muted" x="24" y="{label_y}">{label}</text>
<text class="muted" x="456" y="{label_y}" text-anchor="end">{commits:,} commits</text>
<text class="number added" style="font-size: {size}px" x="24" y="{number_y}">+{added:,}</text>
<text class="number removed" style="font-size: {size}px" x="456" y="{number_y}" text-anchor="end">−{removed:,}</text>
<rect class="added" x="24" y="{bar_y}" width="{added_width}" height="{bar}" rx="2"/>
<rect class="removed" x="{removed_x}" y="{bar_y}" width="{removed_width}" height="{bar}" rx="2"/>"""


@dataclasses.dataclass
class Totals:
    added: int = 0
    removed: int = 0
    commits: int = 0


def render_card(totals: list[Totals]) -> str:
    bar_width, gap = 432, 3
    rows: list[str] = []
    top = 0
    for (label, _, size, bar), total in zip(PERIODS, totals):
        added_width = round((bar_width - gap) * total.added / max(total.added + total.removed, 1))
        rows.append(ROW.format(
            label=label,
            label_y=top + 30,
            number_y=top + 36 + size,
            bar_y=top + 46 + size,
            size=size,
            bar=bar,
            added=total.added,
            removed=total.removed,
            commits=total.commits,
            added_width=added_width,
            removed_x=24 + added_width + gap,
            removed_width=bar_width - gap - added_width,
        ))
        top += 46 + size + bar
    return CARD.format(height=top + 20, border=top + 19, rows="\n".join(rows))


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
    totals = [Totals() for _ in PERIODS]
    now = time.time()
    with tempfile.TemporaryDirectory() as root:
        for index, (name, token) in enumerate(repositories):
            target = f"{root}/{index}"
            run("gh", "repo", "clone", name, target, "--", "--bare", "--quiet", token=token)
            log = run(
                "git", "-C", target, "log", "--all", "--no-merges",
                "--author=Neyu703", "--numstat", "--format=@%H %at",
                token=token,
            )
            matching: list[Totals] = []
            for line in log.splitlines():
                if line.startswith("@"):
                    commit, authored = line.split()
                    age_days = (now - int(authored)) / 86_400
                    matching = [] if commit in seen else [
                        total for (_, days, _, _), total in zip(PERIODS, totals) if age_days <= days
                    ]
                    seen.add(commit)
                    for total in matching:
                        total.commits += 1
                    continue
                parts = line.split("\t")
                if len(parts) == 3 and parts[0] != "-" and not EXCLUDED.search(parts[2]):
                    for total in matching:
                        total.added += int(parts[0])
                        total.removed += int(parts[1])

    pathlib.Path("stats.svg").write_text(render_card(totals), "utf-8")


if __name__ == "__main__":
    main()
