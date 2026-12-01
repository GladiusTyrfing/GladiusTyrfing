import datetime
import json
import os
import sys
import urllib.parse
import urllib.request
from xml.sax.saxutils import escape

USER = os.environ.get("STATS_USER", "GladiusTyrfing")
TITLE = os.environ.get("STATS_TITLE", "Gladius_Tyrfing")
PRIVATE = bool(os.environ.get("STATS_TOKEN"))
TOKEN = os.environ.get("STATS_TOKEN") or os.environ.get("GITHUB_TOKEN") or ""
OUT = sys.argv[1] if len(sys.argv) > 1 else "assets"
API = "https://api.github.com"

THEMES = {
    "dark": {"bg": "#0d1117", "border": "#30363d", "title": "#58a6ff", "text": "#c9d1d9", "muted": "#8b949e",
             "accent": "#e3b341", "ring_bg": "#21262d", "ring": "#58a6ff"},
    "light": {"bg": "#ffffff", "border": "#d0d7de", "title": "#0969da", "text": "#1f2328", "muted": "#59636e",
              "accent": "#bf8700", "ring_bg": "#eaeef2", "ring": "#0969da"},
}
FALLBACK_COLORS = ["#3572A5", "#f1e05a", "#dea584", "#178600", "#e34c26", "#563d7c", "#b07219", "#89e051"]


def request(url, data=None):
    headers = {"User-Agent": "profile-stats", "Accept": "application/vnd.github+json"}
    if TOKEN:
        headers["Authorization"] = "Bearer " + TOKEN
    req = urllib.request.Request(url, data=data, headers=headers)
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode("utf-8"))


def commit_count(repo, since=None):
    url = "%s/repos/%s/commits?author=%s&per_page=1" % (API, repo["full_name"], USER)
    if since:
        url += "&since=%sT00:00:00Z" % since
    headers = {"User-Agent": "profile-stats", "Accept": "application/vnd.github+json", "Authorization": "Bearer " + TOKEN}
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30) as r:
            body = json.loads(r.read().decode("utf-8"))
            link = r.headers.get("Link") or ""
    except urllib.error.HTTPError as exc:
        if exc.code in (404, 409):
            return 0
        raise
    for part in link.split(","):
        if 'rel="last"' in part:
            q = urllib.parse.urlparse(part[part.index("<") + 1:part.index(">")]).query
            return int(urllib.parse.parse_qs(q)["page"][0])
    return len(body)


def all_repo_commits(repos, since):
    year = total = private_year = 0
    for r in repos:
        y = commit_count(r, since)
        year += y
        total += commit_count(r)
        if r.get("private"):
            private_year += y
    return year, total, private_year


def search_count(kind, q):
    url = "%s/search/%s?q=%s&per_page=1" % (API, kind, urllib.parse.quote(q))
    try:
        return int(request(url).get("total_count", 0))
    except Exception:
        return None


def graphql(q, variables):
    body = json.dumps({"query": q, "variables": variables}).encode()
    d = request(API + "/graphql", body)
    if d.get("errors"):
        raise RuntimeError(d["errors"][0].get("message"))
    return d["data"]


def contributions():
    if not TOKEN:
        return {}
    try:
        q = ("query($l:String!){user(login:$l){contributionsCollection{totalCommitContributions "
             "restrictedContributionsCount contributionCalendar{totalContributions} contributionYears}}}")
        c = graphql(q, {"l": USER})["user"]["contributionsCollection"]
        out = {"year_commits": c["totalCommitContributions"], "year_contrib": c["contributionCalendar"]["totalContributions"],
               "year_private": c["restrictedContributionsCount"]}
        years = c.get("contributionYears") or []
        if years:
            parts = ['y%d:contributionsCollection(from:"%d-01-01T00:00:00Z",to:"%d-12-31T23:59:59Z")'
                     "{totalCommitContributions contributionCalendar{totalContributions}}" % (y, y, y) for y in years]
            d = graphql("query($l:String!){user(login:$l){%s}}" % " ".join(parts), {"l": USER})["user"]
            out["all_commits"] = sum(v["totalCommitContributions"] for v in d.values())
            out["all_contrib"] = sum(v["contributionCalendar"]["totalContributions"] for v in d.values())
        return out
    except Exception as exc:
        note("warning", "Could not read contributions: %s" % exc)
        return {}


def list_repos():
    repos = []
    page = 1
    while True:
        if PRIVATE:
            url = "%s/user/repos?per_page=100&affiliation=owner&visibility=all&page=%d" % (API, page)
        else:
            url = "%s/users/%s/repos?per_page=100&type=owner&page=%d" % (API, USER, page)
        try:
            batch = request(url)
        except Exception as exc:
            if PRIVATE and page == 1:
                note("warning", "Private repository list failed (%s), using public data" % exc)
                globals()["PRIVATE"] = False
                continue
            raise
        repos += batch
        if len(batch) < 100:
            break
        page += 1
    return repos


REPOS = []


def collect():
    REPOS[:] = list_repos()
    own = [r for r in REPOS if not r.get("fork")]
    langs = {}
    for r in own:
        try:
            for k, v in request(r["languages_url"]).items():
                langs[k] = langs.get(k, 0) + v
        except Exception:
            pass
    since = (datetime.date.today() - datetime.timedelta(days=365)).isoformat()
    c = contributions()
    commits = c.get("year_commits")
    all_commits = c.get("all_commits")
    contrib = c.get("year_contrib")
    if PRIVATE:
        try:
            year, total, private_year = all_repo_commits(own, since)
            if year >= (commits or 0):
                commits, all_commits = year, total
                if contrib is not None:
                    contrib += private_year
        except Exception as exc:
            note("warning", "Could not count commits per repository: %s" % exc)
    if not commits:
        commits = search_count("commits", "author:%s committer-date:>=%s" % (USER, since))
    return {
        "stars": sum(r.get("stargazers_count", 0) for r in own if not r.get("private")),
        "commits": commits,
        "contrib": contrib,
        "all_commits": all_commits,
        "all_contrib": c.get("all_contrib"),
        "prs": search_count("issues", "author:%s type:pr" % USER),
        "issues": search_count("issues", "author:%s type:issue" % USER),
        "private": PRIVATE,
        "langs": langs,
    }


def fmt(n):
    if n is None:
        return "-"
    if n >= 1000:
        return ("%.1fk" % (n / 1000)).replace(".0k", "k")
    return str(n)


def diamond(x, y, c):
    return '<path d="M%g %gl5 5-5 5-5-5z" fill="%s"/>' % (x, y - 5, c)


def frame(w, h, t, body):
    return ('<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" viewBox="0 0 %d %d">'
            '<style>text{font-family:"Segoe UI",Ubuntu,"Helvetica Neue",Sans-Serif}'
            '.t{font-size:18px;font-weight:600;fill:%s}.l{font-size:14px;font-weight:600;fill:%s}'
            '.v{font-size:14px;font-weight:700;fill:%s}.m{font-size:12px;fill:%s}</style>'
            '<rect x=".5" y=".5" rx="6" width="%d" height="%d" fill="%s" stroke="%s"/>%s</svg>'
            % (w, h, w, h, t["title"], t["text"], t["text"], t["muted"], w - 1, h - 1, t["bg"], t["border"], body))


def stats_svg(s, t):
    rows = [("Total Stars Earned", s["stars"]), ("Commits (last year)", s["commits"]),
            ("Total Commits (all time)", s["all_commits"] if s["all_commits"] != s["commits"] else None),
            ("Contributions (last year)", s["contrib"]), ("Pull Requests", s["prs"]), ("Issues", s["issues"])]
    rows = [r for r in rows if r[1]][:5]
    body = ['<text class="t" x="25" y="35">%s\'s GitHub Stats</text>' % escape(TITLE)]
    top = 72 + (5 - len(rows)) * 12
    for i, (label, val) in enumerate(rows):
        y = top + i * 25
        body.append('<g class="f" style="animation-delay:%dms">%s<text class="l" x="45" y="%d">%s:</text>'
                    '<text class="v" x="235" y="%d">%s</text></g>'
                    % (150 + i * 120, diamond(30, y - 5, t["accent"]), y, escape(label), y, fmt(val)))
    main = s["contrib"] if s["contrib"] else s["commits"] or 0
    label = "contributions" if s["contrib"] else "commits"
    r = 42
    circ = 2 * 3.14159 * r
    frac = min(1.0, max(0.08, main / 365.0)) if main else 0.0
    cx, cy = 360, 112
    body.append('<circle cx="%d" cy="%g" r="%d" fill="none" stroke="%s" stroke-width="7"/>' % (cx, cy, r, t["ring_bg"]))
    body.append('<circle cx="%d" cy="%g" r="%d" fill="none" stroke="%s" stroke-width="7" stroke-linecap="round" '
                'stroke-dasharray="%.1f %.1f" transform="rotate(-90 %d %g)"/>'
                % (cx, cy, r, t["ring"], circ * frac, circ, cx, cy))
    body.append('<text x="%d" y="%g" text-anchor="middle" style="font-size:24px;font-weight:800;fill:%s">%s</text>'
                % (cx, cy + 5, t["text"], fmt(main)))
    body.append('<text class="m" x="%d" y="%g" text-anchor="middle">%s</text>' % (cx, cy + 22, label))
    return frame(440, 195, t, "".join(body))


def langs_svg(s, t, colors):
    total = sum(s["langs"].values()) or 1
    top = sorted(s["langs"].items(), key=lambda kv: -kv[1])[:6]
    body = ['<text class="t" x="25" y="35">Most Used Languages</text>',
            '<clipPath id="c"><rect x="25" y="52" width="250" height="8" rx="4"/></clipPath><g clip-path="url(#c)">']
    x = 25.0
    for i, (name, size) in enumerate(top):
        w = 250.0 * size / total
        body.append('<rect x="%.2f" y="52" width="%.2f" height="8" fill="%s"/>' % (x, w + 0.5, colors(name, i)))
        x += w
    if x < 275:
        body.append('<rect x="%.2f" y="52" width="%.2f" height="8" fill="%s"/>' % (x, 275 - x, t["ring_bg"]))
    body.append("</g>")
    for i, (name, size) in enumerate(top):
        col, row = i % 2, i // 2
        x, y = 25 + col * 135, 92 + row * 28
        body.append('<g class="f" style="animation-delay:%dms"><circle cx="%d" cy="%d" r="5" fill="%s"/>'
                    '<text class="m" x="%d" y="%d" style="fill:%s">%s %.2f%%</text></g>'
                    % (150 + i * 120, x + 5, y - 4, colors(name, i), x + 15, y, t["text"], escape(name), 100.0 * size / total))
    return frame(300, 195, t, "".join(body))


def lang_colors():
    try:
        req = urllib.request.Request("https://raw.githubusercontent.com/ozh/github-colors/master/colors.json",
                                     headers={"User-Agent": "profile-stats"})
        with urllib.request.urlopen(req, timeout=30) as r:
            table = json.loads(r.read().decode("utf-8"))
    except Exception:
        table = {}

    def pick(name, i):
        c = (table.get(name) or {}).get("color")
        return c or FALLBACK_COLORS[i % len(FALLBACK_COLORS)]
    return pick


NOTES = []


def note(level, text):
    NOTES.append(text)
    if os.environ.get("GITHUB_ACTIONS"):
        print("::%s::%s" % (level, text))
    else:
        print(level.upper() + ":", text)


def report(s, repos):
    private = sum(1 for r in repos if r.get("private"))
    if not os.environ.get("STATS_TOKEN"):
        note("warning", "STATS_TOKEN secret not found: the cards only show public data")
    elif not s["private"]:
        note("warning", "STATS_TOKEN was found but could not list your private repositories (check the token's repository access)")
    else:
        note("notice", "STATS_TOKEN works: %d repositories read, %d private" % (len(repos), private))
    note("notice", "Commits (last year): %s, contributions (last year): %s, all-time commits: %s"
         % (s["commits"], s["contrib"], s["all_commits"]))
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write("### Stats cards\n\n" + "".join("- %s\n" % n for n in NOTES))


def main():
    s = collect()
    report(s, REPOS)
    colors = lang_colors()
    os.makedirs(OUT, exist_ok=True)
    for name, t in THEMES.items():
        with open(os.path.join(OUT, "stats-%s.svg" % name), "w", encoding="utf-8", newline="\n") as f:
            f.write(stats_svg(s, t))
        with open(os.path.join(OUT, "langs-%s.svg" % name), "w", encoding="utf-8", newline="\n") as f:
            f.write(langs_svg(s, t, colors))
    print(json.dumps({k: v for k, v in s.items() if k != "langs"}), sorted(s["langs"].items(), key=lambda kv: -kv[1])[:6])
    stamp_readme()


def stamp_readme():
    import hashlib
    import re
    readme = os.path.join(os.path.dirname(os.path.abspath(OUT)), "README.md")
    if not os.path.isfile(readme):
        return
    text = open(readme, encoding="utf-8").read()

    def repl(m):
        path = os.path.join(OUT, os.path.basename(m.group(1)))
        digest = hashlib.sha1(open(path, "rb").read()).hexdigest()[:10]
        return "%s?v=%s" % (m.group(1), digest)
    new = re.sub(r"(assets/(?:stats|langs)-(?:dark|light)\.svg)(\?v=[0-9a-f]+)?", repl, text)
    if new != text:
        with open(readme, "w", encoding="utf-8", newline="\n") as f:
            f.write(new)


if __name__ == "__main__":
    main()
