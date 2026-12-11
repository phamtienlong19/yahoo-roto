"""How well does each matchup model forecast? Scores model "m0" against "m1" with the real code of yahoo_roto.py on the finished weeks published on the `data` branch.

    git fetch origin data && python3 research/odds_eval.py [--ref origin/data] [--weeks N] [--runtime]

Lower is better for every error; "spread" is how much results swung compared with how much the model said they would (1.00 = right, above 1 = too sure).
  next week       each week from the second on, forecast from the weeks before it
  leave one out   each week forecast from all the other weeks
  weeks ahead     after week k, each team's total category points over the next 1..N-k weeks (strengths drawn as in the simulation)
Nothing here changes a report; the data branch is only read."""
import argparse
import json
import math
import os
import random
import subprocess
import sys
import tempfile
import time

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
import yahoo_roto as yr  # noqa: E402

MODELS = ("m0", "m1")
DRAWS = 400            # strength draws for the weeks-ahead scores


def git_show(ref, path):
    return subprocess.run(["git", "-C", ROOT, "show", "%s:%s" % (ref, path)], check=True, capture_output=True, text=True, encoding="utf-8").stdout


def load_league(ref, league, limit):
    """(finished weeks, category specs, team ids, published report) from the data branch."""
    report = json.loads(git_show(ref, "%s/report.json" % league))
    listing = subprocess.run(["git", "-C", ROOT, "ls-tree", "--name-only", ref, "_cache/"], check=True, capture_output=True, text=True).stdout.split()
    have = sorted(int(p.rsplit("-", 1)[1][:-5]) for p in listing if p.startswith("_cache/%s-week-" % league) and p.endswith(".json"))
    with tempfile.TemporaryDirectory() as d:
        weeks = []
        for w in [w for w in have if not limit or w <= limit]:
            with open(os.path.join(d, "%s-week-%d.json" % (league, w)), "w", encoding="utf-8") as f:
                f.write(git_show(ref, "_cache/%s-week-%d.json" % (league, w)))
            weeks.append(yr._cache_get(d, league, w))
    headers = list(next(iter(weeks[0]["teams"].values()))["cols"])
    specs, _ = yr.plan([c["cat"] for c in report["categories"]], headers)
    return weeks, specs, sorted(weeks[0]["teams"]), report


def moments(dist):
    mean = sum(h * 0.5 * q for h, q in enumerate(dist))
    return mean, sum((h * 0.5 - mean) ** 2 * q for h, q in enumerate(dist))


def score_week(train, week, specs, ids, model):
    """One row per matchup of `week`, forecast from the weeks in `train`."""
    st = yr.strengths(train, specs, ids)
    tot = yr.totals([week], week["teams"])
    ncat = len(st)
    rows = []
    for a, b in week["matchups"]:
        res = yr.head_to_head(tot[a], tot[b], specs)
        if sum(res) == 0:
            continue
        dist = yr.cat_win_distribution(a, b, st, predictive=True, model=model)
        seen, cum, rps = 2 * res[0] + res[2], 0.0, 0.0                       # category half points the first team took
        for h, q in enumerate(dist[:-1]):
            cum += q
            rps += 0.5 * (cum - (1.0 if seen <= h else 0.0)) ** 2
        mean, var = moments(dist)
        p = sum(dist[ncat + 1:]) + 0.5 * dist[ncat]
        y = 1.0 if res[0] > res[1] else 0.0 if res[0] < res[1] else 0.5
        cat_brier = 0.0
        for sp in specs:
            one = yr.cat_win_distribution(a, b, {sp["cat"]: st[sp["cat"]]}, predictive=True, model=model)
            x, z = yr.cat_value(tot[a], sp), yr.cat_value(tot[b], sp)
            won = 0.5 if x is None or z is None or x == z else (1.0 if (x < z) == sp["lower"] else 0.0)
            cat_brier += (one[2] + 0.5 * one[1] - won) ** 2 / len(specs)
        rows.append({"rps": rps, "swing": (seen / 2 - mean) ** 2, "var": var, "brier": (p - y) ** 2, "cat": cat_brier})
    return rows


def ahead(weeks, specs, ids, model, league):
    """One row per team and horizon: its category points over the next h weeks, forecast after week k."""
    rows = []
    for k in range(1, len(weeks)):
        st = yr.strengths(weeks[:k], specs, ids)
        z = yr.strength_draws(st, ids, DRAWS, random.Random(int(league) * 100 + k), model)
        per = []                                                            # per draw, per later week: {team: (mean, variance)}
        for g in range(DRAWS):
            drawn = {c: {t: v["mean"][t] + (v["se"][t] * z[c][t][g] if t in z[c] else 0.0) for t in ids} for c, v in st.items()}
            later = []
            for week in weeks[k:]:
                got = {}
                for a, b in week["matchups"]:
                    mean, var = moments(yr.cat_win_distribution(a, b, st, drawn, model=model))
                    got[a], got[b] = (mean, var), (len(st) - mean, var)
                later.append(got)
            per.append(later)
        seen = {t: 0.0 for t in ids}
        for h, week in enumerate(weeks[k:], 1):
            tot = yr.totals([week], ids)
            for a, b in week["matchups"]:
                r = yr.head_to_head(tot[a], tot[b], specs)
                seen[a] += r[0] + r[2] / 2
                seen[b] += r[1] + r[2] / 2
            for t in ids:
                means = [sum(d[i][t][0] for i in range(h)) for d in per]
                mu = sum(means) / DRAWS
                var = sum(sum(d[i][t][1] for i in range(h)) for d in per) / DRAWS + sum((m - mu) ** 2 for m in means) / DRAWS
                sg = math.sqrt(var)
                x = (seen[t] - mu) / sg
                crps = sg * (x * (2 * yr._phi(x) - 1) + 2 * math.exp(-x * x / 2) / math.sqrt(2 * math.pi) - 1 / math.sqrt(math.pi))
                rows.append({"crps": crps, "swing": (seen[t] - mu) ** 2, "var": var, "in80": abs(x) <= 1.2816})
    return rows


def mean_of(rows, key):
    return sum(r[key] for r in rows) / len(rows)


def spread(rows):
    return sum(r["swing"] for r in rows) / sum(r["var"] for r in rows)


def line(label, rows):
    return "  %-4s n=%-4d category error %.4f   spread %.2f   matchup Brier %.4f   category Brier %.4f" % (
        label, len(rows), mean_of(rows, "rps"), spread(rows), mean_of(rows, "brier"), mean_of(rows, "cat"))


def runtime(ref, league, weeks, specs, ids, report):
    """Seconds for one full odds pass (current odds and every past week's) under each model, from an empty odds cache."""
    odds = report["odds"]
    schedule = {int(w): [tuple(p) for p in pairs] for w, pairs in odds["schedule"].items()}
    settings = {"playoff_teams": odds["spots"], "playoff_start": odds["regularWeeks"] + 1, "div_winners": odds["divisionWinners"],
                "divisions": {int(t): v["division"] for t, v in odds["teams"].items() if v.get("division")}}
    done = len(weeks)
    live = {"week": done + 1, "matchups": [list(p) for p in schedule[done + 1]], "teams": {}}
    pts = yr.cat_points_through(weeks, specs, ids)[-1]
    record = {t: (pts[t], 0, 0) for t in ids}
    out, saved = {}, yr.ODDS_MODEL
    for model in MODELS:
        with tempfile.TemporaryDirectory() as d:
            now = time.time()
            with open(os.path.join(d, "%s-schedule.json" % league), "w", encoding="utf-8") as f:
                json.dump({str(w): {"at": now, "pairs": [list(p) for p in pairs]} for w, pairs in schedule.items()}, f)
            yr.ODDS_MODEL = model
            t0 = time.time()
            try:
                block = yr.odds_block(settings, weeks + [live], specs, ids, record, None, league, "", d, now, live=True)
            finally:
                yr.ODDS_MODEL = saved
            out[model] = (time.time() - t0, block)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--ref", default="origin/data")
    ap.add_argument("--weeks", type=int, help="use only the first N finished weeks")
    ap.add_argument("--runtime", action="store_true", help="also time a full odds pass per league and print the playoff chances under both models")
    a = ap.parse_args(argv)
    with open(os.path.join(ROOT, "leagues.json"), encoding="utf-8") as f:
        leagues = [str(x) for x in json.load(f)["leagues"]]
    data = {lg: load_league(a.ref, lg, a.weeks) for lg in leagues}
    n = {len(v[0]) for v in data.values()}
    print("data %s, finished weeks per league: %s" % (a.ref, sorted(n)))

    pooled = {m: [] for m in MODELS}
    last = {m: [] for m in MODELS}
    loo = {m: [] for m in MODELS}
    far = {m: [] for m in MODELS}
    for lg, (weeks, specs, ids, _) in data.items():
        print("\nleague %s" % lg)
        for m in MODELS:
            rows = []
            for k in range(1, len(weeks)):
                got = score_week(weeks[:k], weeks[k], specs, ids, m)
                rows += got
                if k == len(weeks) - 1:
                    last[m] += got
            pooled[m] += rows
            bt = yr.backtest(weeks, specs, ids, model=m)
            print(line(m, rows) + "   (page's spread %.2f, Brier %.4f)" % (bt["spreadRatio"], bt["brier"]))
            for k in range(len(weeks)):
                loo[m] += score_week(weeks[:k] + weeks[k + 1:], weeks[k], specs, ids, m)
            far[m] += ahead(weeks, specs, ids, m, lg)
    for title, rows in (("next week, all leagues", pooled), ("newest week alone", last), ("leave one week out", loo)):
        print("\n%s" % title)
        for m in MODELS:
            print(line(m, rows[m]))
    print("\nweeks ahead (total category points)")
    for m in MODELS:
        r = far[m]
        print("  %-4s n=%-4d error (CRPS) %.4f   spread %.2f   inside the 80%% range %.0f%%" % (m, len(r), mean_of(r, "crps"), spread(r), 100 * mean_of(r, "in80")))
    if a.runtime:
        for lg, (weeks, specs, ids, report) in data.items():
            res = runtime(a.ref, lg, weeks, specs, ids, report)
            old, new = res["m0"][1], res["m1"][1]
            print("\nleague %s: a full odds pass takes m0 %.1f s, m1 %.1f s; simulation margin m0 %s, m1 %s" % (lg, res["m0"][0], res["m1"][0], old["margin"], new["margin"]))
            names = {int(t): name for t, name in report["teams"].items()}
            for t in sorted(new["teams"], key=lambda t: -new["teams"][t]["playoff"]):
                print("  %-22s playoffs m0 %5.1f%% -> m1 %5.1f%%   first %5.1f%% -> %5.1f%%" % (
                    names[int(t)][:22], 100 * old["teams"][t]["playoff"], 100 * new["teams"][t]["playoff"], 100 * old["teams"][t]["first"], 100 * new["teams"][t]["first"]))


if __name__ == "__main__":
    main()
