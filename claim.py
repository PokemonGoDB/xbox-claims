#!/usr/bin/env python3
"""Who is translating which Xbox game.

    claim.py list                       every game someone is working on
    claim.py check "Game title"            is it free? (exit 0 free, 1 taken, 2 already in English)
    claim.py claim "Game title" put your name on it (run again to refresh the date)
    claim.py done  "Game title" take your name off (given up)
    claim.py release "Game title" --version 1.0 --url URL
                                        you released a patch: record it and take your name off
    claim.py open                       games with no English patch that nobody has claimed

The list is claims.json in https://github.com/PokemonGoDB/xbox-claims, and the games are titles.json
beside it. Reading needs nothing. Writing submits a public issue and needs an enrolled GitHub account and token: the
GH_TOKEN or GITHUB_TOKEN environment variable, or a signed-in `gh` command. Python 3.8+, no packages.
"""
import argparse
import base64
import datetime
import difflib
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request

REPO = os.environ.get("XBOX_CLAIMS_REPO", "PokemonGoDB/xbox-claims")
BRANCH = "main"
API = "https://api.github.com"
RAW = "https://raw.githubusercontent.com/%s/%s/" % (REPO, BRANCH)

HERE = os.path.dirname(os.path.abspath(__file__))
STALE_DAYS = 30
STATUSES = ("working", "paused")
SYSTEMS = {"xbox": "Xbox"}
ENGLISH = ("none", "partial", "patch", "native")
LANGS = {"en": "English", "es": "Spanish", "it": "Italian", "fr": "French", "de": "German",
         "pt": "Portuguese", "ja": "Japanese", "zh": "Chinese", "ko": "Korean"}
FIELDS = ("game", "system", "who", "language", "status", "since", "updated", "note")


def die(message, code=70):
    print("claim.py: " + message, file=sys.stderr)
    sys.exit(code)


def edit_url(name):
    return "https://github.com/%s/edit/%s/%s" % (REPO, BRANCH, name)


# ---------------------------------------------------------------- GitHub

_token = False


def token():
    global _token
    if _token is False:
        _token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or None
        if not _token:
            try:
                out = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True, timeout=15)
                _token = out.stdout.strip() or None
            except (OSError, subprocess.SubprocessError):
                _token = None
    return _token


def http(url, tok=None, method="GET", body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("User-Agent", "xbox-claims")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    if "api.github.com" in url:
        req.add_header("Accept", "application/vnd.github+json")
        if tok:
            req.add_header("Authorization", "Bearer " + tok)
    with urllib.request.urlopen(req, timeout=30) as response:
        return response.read()


def tidy(data):
    """Fill in what a hand edit left out, so one bad block never stops the others being read."""
    if not isinstance(data, dict) or not isinstance(data.get("claims"), list):
        die("claims.json is not in the expected shape; fix it by hand:\n  " + edit_url("claims.json"))
    data["claims"] = [c for c in data["claims"] if isinstance(c, dict) and isinstance(c.get("game"), str)]
    for c in data["claims"]:
        for field in FIELDS:
            if not isinstance(c.get(field), str):
                c[field] = {"status": "working", "language": "English", "note": "",
                            "updated": c.get("since") if isinstance(c.get("since"), str) else "?"}.get(field, "?")
    return data


def read(name, local, fix=lambda d: d):
    """Return (data, sha) for one JSON file of the repository. sha is None for a local file or a public read."""
    if local:
        with open(os.path.join(HERE, name), encoding="utf-8") as f:
            text = f.read()
        try:
            return fix(json.loads(text)), None
        except ValueError as e:
            die("%s is not valid JSON (%s)" % (name, e))
    try:
        meta = json.loads(http("%s/repos/%s/contents/%s?ref=%s" % (API, REPO, name, BRANCH), token()))
        if meta.get("content"):
            return fix(json.loads(base64.b64decode(meta["content"]).decode("utf-8"))), meta["sha"]
        # Over 1 MB the contents API leaves the content out; fetch it by blob.
        blob = json.loads(http("%s/repos/%s/git/blobs/%s" % (API, REPO, meta["sha"]), token()))
        return fix(json.loads(base64.b64decode(blob["content"]).decode("utf-8"))), meta["sha"]
    except ValueError as e:
        die("%s is not valid JSON (%s); fix it by hand:\n  %s" % (name, e, edit_url(name)))
    except urllib.error.HTTPError as e:
        if e.code not in (403, 429):  # rate limit without a token: read the public copy instead
            die("cannot read %s (%s)" % (name, e))
    except urllib.error.URLError as e:
        die("cannot reach GitHub (%s)" % e.reason)
    return fix(json.loads(http(RAW + name).decode("utf-8"))), None


def dump(name, data):
    if name == "titles.json":
        # One game per line keeps diffs readable and hand edits easy.
        head = {k: v for k, v in data.items() if k != "titles"}
        lines = ["{"] + ["%s: %s," % (json.dumps(k), json.dumps(v, ensure_ascii=False)) for k, v in head.items()]
        lines.append('"titles": [')
        lines.append(",\n".join(json.dumps(t, ensure_ascii=False) for t in data["titles"]))
        lines += ["]", "}"]
        return "\n".join(lines) + "\n"
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def change(name, local, edit, fix=lambda d: d):
    # Only --local and the trusted workflow edit files. Remote clients submit intent.
    assert local
    data, _ = read(name, True, fix)
    if edit(data):
        with open(os.path.join(HERE, name), "w", encoding="utf-8") as f:
            f.write(dump(name, data))


REQUEST = "[claim.py] "


def submit(args):
    if not token():
        die("Sign in with gh auth login or set GH_TOKEN to submit a public issue.")
    game = need_game(Titles(False), args.game)
    data = {k: v for k, v in vars(args).items() if k not in ("local", "run") and v is not None}
    data["game"] = game
    if not args.who and os.environ.get("XBOX_CLAIM_WHO"):
        data["who"] = os.environ["XBOX_CLAIM_WHO"]
    title = REQUEST + ("preview " if args.dry_run else "") + args.command + " " + game
    url = "%s/repos/%s/issues" % (API, REPO)
    try:
        issue = json.loads(http(url, token(), "POST", {"title": title, "body": json.dumps(data)}))
    except (OSError, ValueError) as e:
        die("Cannot confirm submission (%s). Check https://github.com/%s/issues before retrying." % (e, REPO))
    print("Request: " + issue["html_url"], flush=True)
    for _ in range(30):
        time.sleep(4)
        try:
            comments = json.loads(http("%s/%d/comments" % (url, issue["number"]), token()))
        except (OSError, ValueError):
            continue
        for comment in comments:
            if comment["user"]["login"] == "github-actions[bot]" and comment["body"].startswith(REQUEST):
                result = comment["body"][len(REQUEST):]
                print(result)
                return {"Accepted": 0, "Taken": 1, "Review": 3}.get(result.split(":", 1)[0], 70)
    die("Result pending. Check the request above before retrying.", 75)


def load_claims(local):
    return read("claims.json", local, tidy)


# ---------------------------------------------------------------- titles

def base(name):
    return re.sub(r"\s*\([^)]*\)", "", name).strip()


def norm(text):
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


class Titles:
    def __init__(self, local=True):
        path = os.path.join(HERE, "titles.json")
        if local and os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                self.data = json.load(f)
        else:
            self.data = json.loads(http(RAW + "titles.json").decode("utf-8"))
        self.rows = self.data["titles"]
        self.system, self.by_crc, self.by_norm, self.row = {}, {}, {}, {}
        for row in self.rows:
            game = row["game"]
            system = SYSTEMS.get(row["system"], row["system"])
            if system not in self.system.setdefault(game, []):
                self.system[game].append(system)
            for crc in row.get("crc", []):
                self.by_crc[crc.upper()] = game
            self.by_norm[norm(game)] = game
            self.row.setdefault(game, row)
        # Japanese games that came out in English under another name: not on the list, kept so a search for one
        # explains why instead of finding nothing.
        self.released = self.data.get("released_in_english", [])

    def system_of(self, game):
        return " / ".join(self.system.get(game, ["?"]))

    def english(self, game):
        """('native' | 'patch' | 'partial' | 'none', [(by, version, status, url)])."""
        rows = [r for r in self.rows if r["game"] == game]
        kinds = [r.get("english", "none") for r in rows]
        kind = next((k for k in ("native", "patch", "partial") if k in kinds), "none")
        patches = [(p.get("by", "?"), p.get("version", ""), p.get("status", "complete"), p.get("url", ""))
                   for r in rows for p in r.get("patches", [])]
        return kind, patches

    def released_as(self, query):
        """The released_in_english entry this query names (by full name, words or CRC32), or None."""
        q = query.strip().upper()
        want = norm(base(query)) or norm(query)
        words = want.split()
        hits = [r for r in self.released
                if q in [c.upper() for c in r.get("crc", [])] or norm(r["game"]) == want
                or norm(r.get("as", "")) == want]
        if not hits and words:
            hits = [r for r in self.released if all(w in norm(r["game"]) for w in words)]
        return hits[0] if len(hits) == 1 else None

    def find(self, query):
        """Return (game, None) or (None, why)."""
        if query in self.system:
            return query, None
        game, why = self._find(query)
        rel = self.released_as(query)
        want = norm(base(query)) or norm(query)
        exact_rel = rel and (want in (norm(rel["game"]), norm(rel.get("as", "")))
                             or query.strip().upper() in [c.upper() for c in rel.get("crc", [])])
        if game and not (exact_rel and norm(game) != want):
            return game, None
        if game and not exact_rel:
            rel = None
        game = None if rel else game
        if rel:
            why = "%s came out in English as %s (%s), so it is not on the list. Source: %s" % (
                rel["game"], rel.get("as", "?"), " and ".join(rel.get("regions", [])) + (
                    ", " + str(rel["year"]) if rel.get("year") else ""), rel.get("source", "?"))
        return game, why

    def _find(self, query):
        if query in self.system:
            return query, None
        if re.fullmatch(r"[0-9A-Fa-f]{8}", query.strip()):
            game = self.by_crc.get(query.strip().upper())
            return (game, None) if game else (None, "no title has the CRC32 %s" % query.upper())
        want = norm(base(query)) or norm(query)
        if want in self.by_norm:
            return self.by_norm[want], None
        words = want.split()
        hits = sorted(g for n, g in self.by_norm.items() if all(w in n for w in words))
        if len(hits) == 1:
            return hits[0], None
        if hits:
            return None, "%d titles match \"%s\"; be more specific:\n  %s" % (
                len(hits), query, "\n  ".join(hits[:15]) + ("\n  ..." if len(hits) > 15 else ""))
        def score(name):
            parts = name.split()
            return sum(max(difflib.SequenceMatcher(None, w, t).ratio() for t in parts) for w in words) / len(words)
        near = sorted((n for n in self.by_norm if score(n) >= 0.7), key=score, reverse=True)[:5] if words else []
        hint = "; did you mean:\n  " + "\n  ".join(self.by_norm[n] for n in near) if near else ""
        return None, ("no Xbox title matches \"%s\"%s\n(Games released in English anywhere "
                      "are not on the list.)" % (query, hint))


def language(text):
    text = (text or "English").strip()
    return LANGS.get(text.lower(), text[:1].upper() + text[1:])


# ---------------------------------------------------------------- commands

def today():
    return datetime.datetime.now(datetime.timezone.utc).date().isoformat()


def age(claim):
    try:
        then = datetime.date.fromisoformat(claim.get("updated") or claim.get("since"))
    except (TypeError, ValueError):
        return 0
    return (datetime.datetime.now(datetime.timezone.utc).date() - then).days


def same(a, b):
    return (a or "").lower() == (b or "").lower()


def me(args, needed=False):
    who = args.who or os.environ.get("XBOX_CLAIM_WHO")
    if not who and not args.local and token():
        try:
            who = json.loads(http(API + "/user", token()))["login"]
        except (OSError, ValueError, KeyError):
            who = None
    if not who and needed:
        die("who are you? Add --who YOUR_GITHUB_NAME (or sign in with `gh auth login`)")
    return who


def describe(claim):
    text = "%s, %s, %s since %s" % (claim["who"], claim["language"], claim["status"], claim["since"])
    if claim.get("updated") and claim["updated"] != claim["since"]:
        text += ", updated %s" % claim["updated"]
    if age(claim) > STALE_DAYS:
        text += " (STALE: no update for %d days, ask them)" % age(claim)
    if claim.get("note"):
        text += " - " + claim["note"]
    return text


def patch_text(p):
    by, version, status, url = p
    text = by + (" v" + version if version else "") + (" (unfinished)" if status == "partial" else "")
    return text + (" " + url if url else "")


def need_game(titles, query):
    if not titles.system:
        die("This catalog is still being prepared. Claims are not open yet.", 64)
    game, why = titles.find(query)
    if not game:
        if why.split(" came out in English as ")[0] in [r["game"] for r in titles.released]:
            print("ALREADY IN ENGLISH: " + why)
            sys.exit(2)
        die(why, 64)
    return game


def cmd_list(args):
    data, _ = load_claims(args.local)
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return 0
    claims = sorted(data["claims"], key=lambda c: norm(c["game"]))
    if not claims:
        print("No registered claims.")
    for c in claims:
        print("%s (%s): %s" % (c["game"], c["system"], describe(c)))
    return 0


def cmd_check(args):
    titles = Titles(args.local)
    game = need_game(titles, args.game)
    lang, who = language(args.lang), me(args)
    data, _ = load_claims(args.local)
    claims = [c for c in data["claims"] if norm(c["game"]) == norm(game)]
    kind, patches = titles.english(game)
    print("%s (%s)" % (game, titles.system_of(game)))
    for c in claims:
        print("  In progress: " + describe(c))
    for p in patches:
        print("  English patch: " + patch_text(p))
    others = [c for c in claims if same(c["language"], lang) and not same(c["who"], who)]
    mine = [c for c in claims if same(c["language"], lang) and same(c["who"], who)]
    if others:
        print("TAKEN: %s is working on the %s translation. Do not start; ask them first." % (
            " and ".join(c["who"] for c in others), lang))
        return 1
    if mine:
        print("YOURS: you have claimed it.")
        return 0
    if same(lang, "English") and kind == "native":
        print("ALREADY IN ENGLISH: this release has English text. Check it before claiming.")
        return 2
    if same(lang, "English") and kind == "patch":
        print("FREE, BUT ALREADY TRANSLATED: there is a complete English patch. Decide whether a second one "
              "is worth it.")
        return 2
    if same(lang, "English") and kind == "partial":
        print("FREE: only an unfinished English patch exists. Ask its author before starting over.")
        return 0
    print("FREE: no registered %s claim. Check for unlisted projects and releases first." % lang)
    return 0


def cmd_claim(args):
    titles = Titles(args.local)
    game = need_game(titles, args.game)
    lang, who = language(args.lang), me(args, needed=True)
    result = {}

    def edit(data):
        claims = data["claims"]
        others = [c for c in claims
                  if norm(c["game"]) == norm(game) and same(c["language"], lang) and not same(c["who"], who)]
        if others and not args.anyway:
            result["taken"] = others
            return None
        for c in claims:
            if norm(c["game"]) == norm(game) and same(c["language"], lang) and same(c["who"], who):
                c["updated"], c["status"] = today(), args.status
                if args.note is not None:
                    c["note"] = args.note
                result["text"] = "Refreshed: " + game
                return "%s: still on %s (%s)" % (who, game, lang)
        claims.append({"game": game, "system": titles.system_of(game), "who": who, "language": lang,
                       "status": args.status, "since": today(), "updated": today(), "note": args.note or ""})
        claims.sort(key=lambda c: (norm(c["game"]), c["language"], c["who"].lower()))
        result["text"] = "Claimed: %s (%s) for %s" % (game, lang, who)
        return "%s claims %s (%s)" % (who, game, lang)

    change("claims.json", args.local, edit, tidy)
    if "taken" in result:
        for c in result["taken"]:
            print("TAKEN: %s - %s" % (game, describe(c)))
        print("Not claimed. Ask them first; --anyway adds your name beside theirs.")
        return 1
    print(result["text"])
    kind, patches = titles.english(game)
    if same(lang, "English"):
        if kind == "native":
            print("Note: this release already has English text.")
        for p in patches:
            print("Note: an English patch already exists: " + patch_text(p))
    return 0


def drop(args, game, who, lang=None):
    result = {}

    def edit(data):
        keep = [c for c in data["claims"] if not (
            norm(c["game"]) == norm(game) and same(c["who"], who) and (not lang or same(c["language"], lang)))]
        if len(keep) == len(data["claims"]):
            return None
        data["claims"] = keep
        result["removed"] = True
        return "%s is no longer on %s" % (who, game)

    change("claims.json", args.local, edit, tidy)
    return bool(result)


def cmd_done(args):
    titles = Titles(args.local)
    game = need_game(titles, args.game)
    who = me(args, needed=True)
    removed = drop(args, game, who, language(args.lang) if args.lang else None)
    print("Removed your claim on %s." % game if removed else "You had no claim on %s." % game)
    return 0


def cmd_release(args):
    titles = Titles(args.local)
    game = need_game(titles, args.game)
    who = me(args, needed=True)
    if not language(args.lang) == "English":
        die("titles.json records English patches only; for another language just run `done`", 64)
    status = "partial" if args.partial else "complete"

    def edit(data):
        changed = False
        for row in data["titles"]:
            if row["game"] != game:
                continue
            patches = row.setdefault("patches", [])
            mine = [p for p in patches if same(p.get("by"), args.by or who)]
            entry = {"by": args.by or who, "version": args.version or "", "status": status, "url": args.url or ""}
            if mine:
                mine[0].update(entry)
            else:
                patches.insert(0, entry)
            if row.get("english") != "native":
                row["english"] = "patch" if any(p.get("status") == "complete" for p in patches) else "partial"
            changed = True
        if not changed:
            return None
        data["updated"] = today()
        return "%s released %s v%s" % (args.by or who, game, args.version or "?")

    change("titles.json", args.local, edit)
    removed = drop(args, game, who, "English")
    print("Recorded the %s English patch for %s%s." % (status, game, "; your claim is removed" if removed else ""))
    if status == "partial":
        print("Still working on it? Run `claim` again to keep your name on it.")
    return 0


def cmd_open(args):
    titles = Titles(args.local)
    if not titles.system:
        print("Catalog pending. Claims are closed.")
        return 0
    data, _ = load_claims(args.local)
    taken = {norm(c["game"]) for c in data["claims"] if same(c["language"], "English")}
    words = norm(args.search or "").split()
    shown = 0
    for row in titles.rows:
        kind = row.get("english", "none")
        if kind in ("native", "patch") or (kind == "partial" and not args.partial):
            continue
        if args.system and row["system"] != args.system:
            continue
        if norm(row["game"]) in taken or not all(w in norm(row["game"]) for w in words):
            continue
        print("%-4s %s%s" % (row["system"].upper(), row["game"], "  (unfinished patch exists)" if kind == "partial" else ""))
        shown += 1
    print("%d games with no recorded claim or complete patch%s." % (
        shown, "" if args.partial else " (add --partial for games with only an unfinished patch)"))
    return 0


def problems(data, titles):
    out = []
    if not isinstance(data, dict) or not isinstance(data.get("claims"), list):
        return ['claims.json must be {"schema": 1, "claims": [...]}']
    for i, c in enumerate(data["claims"], 1):
        where = "claim %d (%s)" % (i, c.get("game", "?") if isinstance(c, dict) else "?")
        if not isinstance(c, dict):
            out.append(where + ": not an object")
            continue
        for field in FIELDS:
            if not isinstance(c.get(field), str):
                out.append("%s: \"%s\" is missing or not text" % (where, field))
        if isinstance(c.get("game"), str) and c["game"] not in titles.system:
            found, _ = titles.find(c["game"])
            out.append("%s: unknown game%s" % (where, "; use \"%s\"" % found if found else ""))
        if c.get("status") not in STATUSES:
            out.append("%s: status must be one of %s" % (where, ", ".join(STATUSES)))
        for field in ("since", "updated"):
            try:
                datetime.date.fromisoformat(c.get(field, ""))
            except (TypeError, ValueError):
                out.append("%s: \"%s\" must be a date like 2026-12-12" % (where, field))
    seen = set()
    for i, row in enumerate(titles.rows, 1):
        where = "titles.json entry %d (%s)" % (i, row.get("game", "?"))
        if not isinstance(row.get("game"), str) or row.get("system") not in SYSTEMS:
            out.append(where + ": needs \"game\" and \"system\"")
            continue
        if (row["game"], row["system"]) in seen:
            out.append(where + ": listed twice")
        seen.add((row["game"], row["system"]))
        if row.get("english") not in ENGLISH:
            out.append("%s: english must be one of %s" % (where, ", ".join(ENGLISH)))
        for p in row.get("patches", []):
            if not isinstance(p, dict) or not isinstance(p.get("by"), str) or p.get("status") not in ("complete", "partial"):
                out.append(where + ": each patch needs \"by\" and a status of complete or partial")
        has = {p.get("status") for p in row.get("patches", []) if isinstance(p, dict)}
        want = "native" if row.get("english") == "native" else "patch" if "complete" in has else "partial" if has else "none"
        if row.get("english") != want:
            out.append("%s: english is \"%s\" but its patches say \"%s\"" % (where, row.get("english"), want))
    return out


def cmd_validate(args):
    data, _ = read("claims.json", args.local)
    found = problems(data, Titles(args.local))
    for line in found:
        print(line)
    print("claims.json and titles.json: %d claims, %s" % (
        len(data.get("claims", [])) if isinstance(data, dict) else 0,
        "%d problems" % len(found) if found else "ok"))
    return 1 if found else 0


def cell(text):
    return re.sub(r"\s+", " ", str(text)).replace("|", "\\|").replace("<", "&lt;").strip()


def cmd_render(args):
    titles = Titles(True)
    data, _ = load_claims(True)
    claims = sorted(data["claims"], key=lambda c: (norm(c["game"]), c["language"]))
    lines = []
    if not claims:
        lines.append("_No active claims._")
    else:
        lines += ["| Game | System | Who | Language | Status | Since | Last update | English patches already out | Note |",
                  "| --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
        for c in claims:
            kind, patches = titles.english(c["game"])
            out = ", ".join(("[%s](%s)" % (cell(patch_text(p[:3] + ("",))), p[3])) if p[3] else cell(patch_text(p))
                            for p in patches) or ("already in English" if kind == "native" else "none")
            stale = " ⚠️ %d days" % age(c) if age(c) > STALE_DAYS else ""
            lines.append("| **%s** | %s | [%s](https://github.com/%s) | %s | %s | %s | %s%s | %s | %s |" % (
                cell(c["game"]), cell(c["system"]), cell(c["who"]), cell(c["who"]), cell(c["language"]),
                cell(c["status"]), cell(c["since"]), cell(c["updated"]), stale, out, cell(c.get("note", ""))))
        lines.append("")
        lines.append("%d game%s in progress. ⚠️ = no update for more than %d days: ask before assuming it is "
                     "still being worked on." % (len(claims), "" if len(claims) == 1 else "s", STALE_DAYS))
    counts = {k: 0 for k in ENGLISH}
    for row in titles.rows:
        counts[row.get("english", "none")] += 1
    lines.append("")
    lines.append("Of the %d games on the list: %d have no English patch recorded, %d only an unfinished one, "
                 "%d a complete English patch, and %d are already in English." % (
                     len(titles.rows), counts["none"], counts["partial"], counts["patch"], counts["native"]))
    path = os.path.join(HERE, "README.md")
    with open(path, encoding="utf-8") as f:
        readme = f.read()
    start, end = "<!-- board:start -->", "<!-- board:end -->"
    if start not in readme or end not in readme:
        die("README.md has no board markers")
    head, rest = readme.split(start, 1)
    new = head + start + "\n" + "\n".join(lines) + "\n" + end + rest.split(end, 1)[1]
    if new != readme:
        with open(path, "w", encoding="utf-8") as f:
            f.write(new)
    print("README.md board: %d claims%s" % (len(claims), "" if new != readme else " (unchanged)"))
    return 0


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--dry-run", action="store_true", help="preview a remote write without publishing changes")
    p.add_argument("--local", action="store_true", help="use the files beside this script, not GitHub")
    p.add_argument("--who", help="your GitHub name (default: the signed-in GitHub account, or XBOX_CLAIM_WHO)")
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("list", help="every game someone is working on")
    s.add_argument("--json", action="store_true")
    s.set_defaults(run=cmd_list)

    s = sub.add_parser("check", help="is this game free?")
    s.add_argument("game", help="title, part of a title, or the ROM's CRC32")
    s.add_argument("--lang", help="language you would translate into (default English)")
    s.set_defaults(run=cmd_check)

    s = sub.add_parser("claim", help="put your name on a game, or refresh your claim")
    s.add_argument("game")
    s.add_argument("--lang", help="default English")
    s.add_argument("--note", help="short plain text progress note")
    s.add_argument("--status", choices=STATUSES, default="working")
    s.add_argument("--anyway", action="store_true", help="request review for a shared claim")
    s.set_defaults(run=cmd_claim)

    s = sub.add_parser("done", aliases=["drop"], help="take your name off a game")
    s.add_argument("game")
    s.add_argument("--lang", help="only this language (default: all of yours for the game)")
    s.set_defaults(run=cmd_done)

    s = sub.add_parser("release", help="record your released English patch and take your name off")
    s.add_argument("game")
    s.add_argument("--version", help="the patch's version, e.g. 1.0")
    s.add_argument("--url", help="where people get it (a release page)")
    s.add_argument("--by", help="the name the patch is released under (default: your GitHub name)")
    s.add_argument("--partial", action="store_true", help="the patch does not translate the whole game yet")
    s.add_argument("--lang", help=argparse.SUPPRESS)
    s.set_defaults(run=cmd_release)

    s = sub.add_parser("open", help="games with no English patch that nobody has claimed")
    s.add_argument("--system", choices=sorted(SYSTEMS), help="filter by system")
    s.add_argument("--search", help="words the title must contain")
    s.add_argument("--partial", action="store_true", help="also games with only an unfinished patch")
    s.set_defaults(run=cmd_open)

    s = sub.add_parser("validate", help="check claims.json and titles.json")
    s.set_defaults(run=cmd_validate)
    s = sub.add_parser("render", help="redraw the board in README.md (run by GitHub Actions)")
    s.set_defaults(run=cmd_render)

    args = p.parse_args()
    if args.dry_run and (args.local or args.run not in (cmd_claim, cmd_done, cmd_release)):
        p.error("--dry-run is for remote claim, done or release requests")
    if not args.local and args.run in (cmd_claim, cmd_done, cmd_release):
        sys.exit(submit(args))
    sys.exit(args.run(args))


if __name__ == "__main__":
    main()
