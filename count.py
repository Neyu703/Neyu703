"""Write the pushed lines per period, month and language across own and organization repositories into SVG cards."""

import collections
import dataclasses
import datetime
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
PERIODS = (
    ("Last 7 days", 7, 30, 10),
    ("Last 30 days", 30, 22, 7),
    ("Last 12 months", 365, 17, 5),
    ("All time", math.inf, 17, 5),
)

# File extensions per language; files of any other type are left out of the shares.
LANGUAGES = {
    "Python": (".py", ".pyi"),
    "TypeScript": (".ts", ".tsx", ".mts"),
    "JavaScript": (".js", ".jsx", ".mjs", ".cjs"),
    "Delphi": (".pas", ".dpr", ".dpk"),
    "CSS": (".css", ".scss"),
    "HTML": (".html", ".htm"),
    "SQL": (".sql",),
    "PowerShell": (".ps1", ".psm1"),
    "PHP": (".php",),
    "Kotlin": (".kt", ".kts"),
    "C#": (".cs",),
    "Shell": (".sh", ".bash", ".bats", ".cmd", ".bat"),
    "Markdown": (".md",),
    "YAML": (".yml", ".yaml"),
    "TOML": (".toml",),
    "Inno Setup": (".iss",),
    "Gradle": (".gradle",),
    "Mermaid": (".mmd",),
}
LANGUAGE_OF = {
    extension: name
    for name, extensions in LANGUAGES.items()
    for extension in extensions
}
BAR_LANGUAGES = 5
# Languages with fewer lines are not worth a mention.
MIN_LANGUAGE_LINES = 100

STYLE = """<style>
  svg { font-family: -apple-system, "Segoe UI", Helvetica, Arial, sans-serif; }
  .card { fill: #ffffff; stroke: #d0d7de; }
  .muted { fill: #59636e; font-size: 13px; }
  .small { font-size: 11px; }
  .number { font-weight: 700; }
  .added { fill: #1a7f37; }
  .removed { fill: #cf222e; }
  .grid { stroke: #d0d7de; stroke-width: 1; stroke-dasharray: 2 4; }
  .line { fill: none; stroke-width: 2; stroke-linejoin: round; stroke-linecap: round; }
  .line.added { fill: none; stroke: #1a7f37; }
  .line.removed { fill: none; stroke: #cf222e; }
  .line.net { fill: none; stroke: #0969da; stroke-width: 2.5; }
  .net-text { fill: #0969da; }
  .zero { stroke: #59636e; stroke-width: 1; }
  .big { font-size: 28px; font-weight: 700; }
  .ink { fill: #1f2328; font-size: 14px; }
  .track { fill: #59636e; opacity: 0.16; }
  .bar { fill: #0969da; }
  .stop-added { stop-color: #1a7f37; }
  .stop-removed { stop-color: #cf222e; }
  .dot { fill: #0969da; stroke: #ffffff; stroke-width: 2; }
  .ring { fill: none; stroke: #0969da; stroke-width: 2; transform-box: fill-box; transform-origin: center; animation: pulse 2.4s ease-out 2s infinite; opacity: 0; }
  .draw { stroke-dasharray: 1; stroke-dashoffset: 1; animation: draw 1.8s cubic-bezier(0.22, 0.61, 0.36, 1) forwards; }
  .fade { opacity: 0; animation: fade 1.2s ease-out 0.6s forwards; }
  @keyframes draw { to { stroke-dashoffset: 0; } }
  @keyframes fade { to { opacity: 1; } }
  @keyframes pulse { 0% { opacity: 0.8; transform: scale(1); } 100% { opacity: 0; transform: scale(3.2); } }
  @media (prefers-reduced-motion: reduce) {
    .draw, .fade, .ring { animation: none; stroke-dashoffset: 0; opacity: 1; }
    .ring { opacity: 0; }
  }
  @media (prefers-color-scheme: dark) {
    .card { fill: #0d1117; stroke: #30363d; }
    .muted { fill: #9198a1; }
    .ink { fill: #e6edf3; }
    .track { fill: #9198a1; opacity: 0.2; }
    .bar { fill: #58a6ff; }
    .added { fill: #3fb950; }
    .removed { fill: #f85149; }
    .grid { stroke: #30363d; }
    .line.added { stroke: #3fb950; }
    .line.removed { stroke: #f85149; }
    .line.net { stroke: #58a6ff; }
    .net-text { fill: #58a6ff; }
    .zero { stroke: #9198a1; }
    .stop-added { stop-color: #3fb950; }
    .stop-removed { stop-color: #f85149; }
    .dot { fill: #58a6ff; stroke: #0d1117; }
    .ring { stroke: #58a6ff; }
  }
</style>"""

CARD = """<svg xmlns="http://www.w3.org/2000/svg" width="480" height="{height}" viewBox="0 0 480 {height}">
{style}
<rect class="card" x="0.5" y="0.5" width="479" height="{border}" rx="10"/>
{body}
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
        added_width = round(
            (bar_width - gap) * total.added / max(total.added + total.removed, 1)
        )
        rows.append(
            ROW.format(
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
            )
        )
        top += 46 + size + bar
    return CARD.format(
        style=STYLE, height=top + 20, border=top + 19, body="\n".join(rows)
    )


def smooth_path(points: list[tuple[float, float]]) -> str:
    """Catmull-Rom spline through the points as cubic Bézier segments."""
    path = f"M{points[0][0]:.1f},{points[0][1]:.1f}"
    for index in range(len(points) - 1):
        before = points[max(index - 1, 0)]
        start, end = points[index], points[index + 1]
        after = points[min(index + 2, len(points) - 1)]
        first = (
            start[0] + (end[0] - before[0]) / 6,
            start[1] + (end[1] - before[1]) / 6,
        )
        second = (
            end[0] - (after[0] - start[0]) / 6,
            end[1] - (after[1] - start[1]) / 6,
        )
        path += f" C{first[0]:.1f},{first[1]:.1f} {second[0]:.1f},{second[1]:.1f} {end[0]:.1f},{end[1]:.1f}"
    return path


DEFS = """<defs>
  <linearGradient id="fill-added" x1="0" y1="0" x2="0" y2="1">
    <stop class="stop-added" offset="0" stop-opacity="0.55"/>
    <stop class="stop-added" offset="1" stop-opacity="0"/>
  </linearGradient>
  <linearGradient id="fill-removed" x1="0" y1="1" x2="0" y2="0">
    <stop class="stop-removed" offset="0" stop-opacity="0.55"/>
    <stop class="stop-removed" offset="1" stop-opacity="0"/>
  </linearGradient>
  <filter id="glow" x="-5%" y="-30%" width="110%" height="160%">
    <feGaussianBlur stdDeviation="3" result="blur"/>
    <feMerge><feMergeNode in="blur"/><feMergeNode in="SourceGraphic"/></feMerge>
  </filter>
</defs>"""


def card_height() -> int:
    """Height of the stats card; the history card matches it so both sit side by side."""
    return sum(46 + size + bar for _, _, size, bar in PERIODS) + 20


def render_history(monthly: dict[tuple[int, int], Totals]) -> str:
    """Added above and removed below the zero line, with the net change as a glowing line on top."""
    first, last = min(monthly), max(monthly)
    months = (last[0] - first[0]) * 12 + last[1] - first[1] + 1
    labels = [
        (first[0] + (first[1] - 1 + index) // 12, (first[1] - 1 + index) % 12 + 1)
        for index in range(months)
    ]
    totals = [monthly.get(label, Totals()) for label in labels]
    left, width, top, bottom = 24, 432, 96, card_height() - 48
    middle = (top + bottom) / 2
    peak = max(
        [total.added for total in totals] + [total.removed for total in totals] + [1]
    )

    def points(values: list[int]) -> list[tuple[float, float]]:
        return [
            (
                left + width * index / max(months - 1, 1),
                middle - (middle - top) * value / peak,
            )
            for index, value in enumerate(values)
        ]

    def draw_area(kind: str, values: list[int]) -> str:
        path = smooth_path(points(values))
        return f'<path class="fade" fill="url(#fill-{kind})" d="{path} L{left + width},{middle} L{left},{middle} Z"/>'

    def draw_line(kind: str, values: list[int], extra: str = "") -> str:
        return f'<path class="line {kind} draw" pathLength="1" {extra} d="{smooth_path(points(values))}"/>'

    added = [total.added for total in totals]
    net = [total.added - total.removed for total in totals]
    net_points = points(net)
    peak_index = added.index(max(added))
    peak_x, peak_y = points(added)[peak_index]
    peak_anchor = (
        "start"
        if peak_x < left + 90
        else "end"
        if peak_x > left + width - 90
        else "middle"
    )
    peak_year, peak_month = labels[peak_index]
    end_x, end_y = net_points[-1]
    body = [
        '<text class="muted" x="24" y="30">Lines per month</text>',
        (
            f'<text class="big net-text" x="24" y="64">{f"{sum(net):+,}".replace("-", "−")}'
            '<tspan class="muted small"> net, all time</tspan></text>'
        ),
        '<text class="muted small added" x="456" y="30" text-anchor="end">+ added</text>',
        '<text class="muted small removed" x="456" y="46" text-anchor="end">− removed</text>',
        '<text class="muted small net-text" x="456" y="62" text-anchor="end">● net</text>',
        f'<line class="grid" x1="{left}" x2="{left + width}" y1="{top}" y2="{top}"/>',
        f'<line class="grid" x1="{left}" x2="{left + width}" y1="{bottom}" y2="{bottom}"/>',
        f'<text class="muted small" x="{left}" y="{top - 5}">+{peak:,}</text>',
        f'<text class="muted small" x="{left}" y="{bottom + 13}">−{peak:,}</text>',
        draw_area("added", added),
        draw_area("removed", [-total.removed for total in totals]),
        f'<line class="zero" x1="{left}" x2="{left + width}" y1="{middle}" y2="{middle}"/>',
        draw_line("added", added),
        draw_line("removed", [-total.removed for total in totals]),
        '<g filter="url(#glow)">' + draw_line("net", net) + "</g>",
        (
            f'<g class="fade"><circle class="dot" cx="{end_x:.1f}" cy="{end_y:.1f}" r="4.5"/>'
            f'<circle class="ring" cx="{end_x:.1f}" cy="{end_y:.1f}" r="4.5"/></g>'
        ),
        (
            f'<g class="fade"><circle class="added" cx="{peak_x:.1f}" cy="{peak_y:.1f}" r="3"/>'
            f'<text class="muted small" x="{peak_x:.1f}" y="{peak_y - 8:.1f}" text-anchor="{peak_anchor}">'
            f"peak +{max(added):,} · {datetime.date(peak_year, peak_month, 1):%b %Y}</text></g>"
        ),
    ]
    for index, (year, month) in enumerate(labels):
        if month == 1 or index == 0:
            x = left + width * index / max(months - 1, 1)
            anchor = "start" if index == 0 else "middle"
            body.append(
                f'<text class="muted small" x="{x:.1f}" y="{bottom + 32}" text-anchor="{anchor}">{year}</text>'
            )
    return CARD.format(
        style=STYLE + DEFS, height=bottom + 48, border=bottom + 47, body="\n".join(body)
    )


def language_of(path: str) -> str | None:
    # A rename ends in "new.py}" when only the last part of the path changed.
    return LANGUAGE_OF.get(pathlib.PurePosixPath(path.rstrip('"}')).suffix.lower())


def render_languages(lines: collections.Counter[str]) -> str:
    """Every language as its share of all lines added: the largest as bars, the rest as a list."""
    total = max(lines.total(), 1)
    ranked = [
        (name, amount)
        for name, amount in lines.most_common()
        if amount > MIN_LANGUAGE_LINES
    ]
    body = ['<text class="muted" x="24" y="30">Languages, by lines added</text>']
    for index, (name, amount) in enumerate(ranked[:BAR_LANGUAGES]):
        y = 62 + index * 44
        body += [
            f'<text class="ink" x="24" y="{y}">{name}</text>',
            f'<text class="ink number" x="456" y="{y}" text-anchor="end">{amount / total:.1%}</text>',
            f'<rect class="track" x="24" y="{y + 8}" width="432" height="8" rx="4"/>',
            f'<rect class="bar" x="24" y="{y + 8}" width="{432 * amount / total:.1f}" height="8" rx="4"/>',
        ]
    rest = ranked[BAR_LANGUAGES:]
    top = 62 + min(len(ranked), BAR_LANGUAGES) * 44
    rows = math.ceil(len(rest) / 2)
    for index, (name, amount) in enumerate(rest):
        # Two columns, read downwards so the order by size stays visible.
        x, y = 24 + index // rows * 228, top + index % rows * 24
        share = f"{amount / total:.1%}" if amount / total >= 0.0005 else "&lt;0.1%"
        body += [
            f'<text class="muted" x="{x}" y="{y}">{name}</text>',
            f'<text class="muted number" x="{x + 204}" y="{y}" text-anchor="end">{share}</text>',
        ]
    height = top + rows * 24 - 4
    return CARD.format(
        style=STYLE, height=height, border=height - 1, body="\n".join(body)
    )


def run(*command: str, token: str) -> str:
    # Output is captured on purpose: logs of a public repo must not show private repo names.
    environment = {**os.environ, "GH_TOKEN": token}
    result = subprocess.run(
        command,
        env=environment,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
    )
    if result.returncode != 0:
        raise SystemExit(f"{command[0]} failed with exit code {result.returncode}")
    return result.stdout


def required(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise SystemExit(f"{name} is missing")
    return value


def list_repositories(endpoint: str, token: str) -> list[tuple[str, str]]:
    names = run(
        "gh",
        "api",
        "--paginate",
        endpoint,
        "--jq",
        ".[] | select(.fork | not) | .full_name",
        token=token,
    )
    return [(name, token) for name in names.split()]


def main() -> None:
    own_token = required("GH_TOKEN")
    repositories = list_repositories(
        "user/repos?affiliation=owner&per_page=100", own_token
    )
    repositories += list_repositories(
        f"orgs/{required('ORG_NAME')}/repos?per_page=100", required("ORG_TOKEN")
    )
    seen: set[str] = set()
    totals = [Totals() for _ in PERIODS]
    monthly: dict[tuple[int, int], Totals] = {}
    languages: collections.Counter[str] = collections.Counter()
    now = time.time()
    with tempfile.TemporaryDirectory() as root:
        for index, (name, token) in enumerate(repositories):
            target = f"{root}/{index}"
            run(
                "gh",
                "repo",
                "clone",
                name,
                target,
                "--",
                "--bare",
                "--quiet",
                token=token,
            )
            log = run(
                "git",
                "-C",
                target,
                "log",
                "--all",
                "--no-merges",
                "--author=Neyu703",
                "--numstat",
                "--format=@%H %at",
                token=token,
            )
            matching: list[Totals] = []
            month: Totals | None = None
            for line in log.splitlines():
                if line.startswith("@"):
                    commit, authored = line.split()
                    age_days = (now - int(authored)) / 86_400
                    matching = (
                        []
                        if commit in seen
                        else [
                            total
                            for (_, days, _, _), total in zip(PERIODS, totals)
                            if age_days <= days
                        ]
                    )
                    authored_on = datetime.date.fromtimestamp(int(authored))
                    month = (
                        None
                        if commit in seen
                        else monthly.setdefault(
                            (authored_on.year, authored_on.month), Totals()
                        )
                    )
                    seen.add(commit)
                    for total in matching + ([month] if month else []):
                        total.commits += 1
                    continue
                parts = line.split("\t")
                if (
                    len(parts) == 3
                    and parts[0] != "-"
                    and not EXCLUDED.search(parts[2])
                ):
                    for total in matching + ([month] if month else []):
                        total.added += int(parts[0])
                        total.removed += int(parts[1])
                    if month and (language := language_of(parts[2])):
                        languages[language] += int(parts[0])

    pathlib.Path("stats.svg").write_text(render_card(totals), "utf-8")
    pathlib.Path("history.svg").write_text(render_history(monthly), "utf-8")
    pathlib.Path("languages.svg").write_text(render_languages(languages), "utf-8")


if __name__ == "__main__":
    main()
