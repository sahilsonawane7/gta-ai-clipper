"""INTELLIGENCE MEMORY: everything the research learns, kept for good in data/intelligence.db (SQLite, built into Python).

  finding      what we currently know (one row per thing). A refresh UPDATES it; the old version goes to `revision`.
  revision     every earlier version of a finding
  observation  dated measurements (chart ranks, your own video numbers): only ever added
  decision     what YOU did (saved, accepted, rejected, dismissed, restored)
  run          every research run and how it ended
  audit        who changed what, when
  record       the original research: every question to an AI, its full answer, model and time (only ever added)
  youtube_public  other channels' public YouTube data: separate on purpose, with an expiry date (YouTube's rules)

The database itself refuses to delete findings, revisions, decisions, runs and audit lines, and refuses to change or delete
observations. Only numbers that came from YouTube can be removed, because YouTube requires that to be possible.
Every finding says what it is (nature) and whether it may be relied on (trust):
  verified        recorded from a named source or measured on your own channel     -> trusted
  yours           something you typed or chose                                     -> trusted
  interpretation  an AI's reading of sources (your niche, topics, video notes)      -> unreviewed until YOU trust it
  recommendation  an AI's suggestion (ideas, tips)                                 -> unreviewed until YOU trust it
  hypothesis      an AI's unproven guess (why a video may work)                    -> unreviewed until YOU trust it
The database refuses AI findings that arrive as trusted, and a changed AI finding goes back to unreviewed.
Trusting one needs the SQL function dq_user_trust(), which exists only inside this program and says yes only while approve() handles
YOUR click on Trust. So any other program that writes "trusted" into the file is refused. (Whoever removes the rules themselves can get
round them; _check_trust() then takes back every trust without a recorded approval at the next start.)
Dismissing = archived (hidden), never deleted. One backup per day in data/backups/intelligence, and after every
decision, study and research run a checked copy in current/ (latest.db + previous.db).
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from .core import DATA, log

DB = DATA / "intelligence.db"
BACKUPS = DATA / "backups" / "intelligence"
KEEP_BACKUPS = 60
VERSION = "4"                        # analysis version, stored with every finding
_lock = threading.RLock()
_ready: set[str] = set()
NATURE = {"game": "verified", "experiment": "verified", "channel": "yours", "niche": "interpretation", "topic": "interpretation",
          "video": "interpretation", "idea": "recommendation", "video_fact": "verified",
          "video_tip": "recommendation", "video_guess": "hypothesis"}
AI = ("interpretation", "recommendation", "hypothesis")

SCHEMA = """
CREATE TABLE IF NOT EXISTS finding(id INTEGER PRIMARY KEY, kind TEXT NOT NULL, key TEXT NOT NULL, title TEXT NOT NULL, body TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'active', saved INTEGER NOT NULL DEFAULT 0, first_seen REAL NOT NULL, last_seen REAL NOT NULL,
  provider TEXT, version TEXT, source TEXT, source_url TEXT, UNIQUE(kind, key));
CREATE TABLE IF NOT EXISTS revision(id INTEGER PRIMARY KEY, finding_id INTEGER NOT NULL REFERENCES finding(id), at REAL NOT NULL,
  title TEXT, body TEXT NOT NULL, provider TEXT, version TEXT);
CREATE TABLE IF NOT EXISTS observation(id INTEGER PRIMARY KEY, kind TEXT NOT NULL, key TEXT NOT NULL, at REAL NOT NULL, slot TEXT NOT NULL,
  value TEXT NOT NULL, source TEXT NOT NULL, source_url TEXT, UNIQUE(kind, key, slot, source));
CREATE INDEX IF NOT EXISTS obs_k ON observation(kind, key, at);
CREATE TABLE IF NOT EXISTS decision(id INTEGER PRIMARY KEY, at REAL NOT NULL, finding_id INTEGER REFERENCES finding(id), action TEXT NOT NULL, note TEXT);
CREATE TABLE IF NOT EXISTS run(id INTEGER PRIMARY KEY, job TEXT NOT NULL, at REAL NOT NULL, ok INTEGER NOT NULL, detail TEXT);
CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY, at REAL NOT NULL, who TEXT NOT NULL, action TEXT NOT NULL, target TEXT, detail TEXT);
CREATE TABLE IF NOT EXISTS record(id INTEGER PRIMARY KEY, at REAL NOT NULL, job TEXT NOT NULL, provider TEXT NOT NULL, question TEXT NOT NULL, answer TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS youtube_public(kind TEXT NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL, fetched REAL NOT NULL, expires REAL NOT NULL,
  PRIMARY KEY(kind, key));
"""
GUARDS = "".join(f"CREATE TRIGGER IF NOT EXISTS keep_{t} BEFORE DELETE ON {t} BEGIN SELECT RAISE(ABORT, 'Intelligence Memory is never erased'); END;\n"
                 for t in ("finding", "revision", "decision", "run", "audit", "record"))
GUARDS += "".join(f"CREATE TRIGGER IF NOT EXISTS fixed_{t} BEFORE UPDATE ON {t} BEGIN SELECT RAISE(ABORT, 'history cannot be changed'); END;\n"
                  for t in ("revision", "observation", "decision", "run", "audit", "record"))
GUARDS += ("CREATE TRIGGER IF NOT EXISTS keep_observation BEFORE DELETE ON observation WHEN OLD.source NOT LIKE 'youtube%' "
           "BEGIN SELECT RAISE(ABORT, 'Intelligence Memory is never erased'); END;\n")

_kinds = lambda test: ",".join(f"'{k}'" for k, n in NATURE.items() if test(n))          # noqa: E731
_AI_ROW = f"NEW.kind NOT IN ({_kinds(lambda n: n not in AI)})"                            # unknown kinds count as AI
_BAD_ROW = ("NEW.trust NOT IN ('trusted','unreviewed') OR NEW.nature<>CASE NEW.kind " + " ".join(f"WHEN '{k}' THEN '{n}'" for k, n in NATURE.items())
            + " ELSE NEW.nature END OR (NEW.nature IN ('verified','yours') AND (" + _AI_ROW
            + " OR lower(COALESCE(NEW.provider,'')) GLOB '*gemini*' OR lower(COALESCE(NEW.provider,'')) GLOB '*gpt*' OR lower(COALESCE(NEW.provider,'')) GLOB '*ollama*'"
              " OR lower(COALESCE(NEW.provider,'')) GLOB '*qwen*' OR lower(COALESCE(NEW.provider,'')) GLOB '*claude*'))")
GUARDS += f"""
CREATE TRIGGER IF NOT EXISTS trust4_insert BEFORE INSERT ON finding WHEN {_AI_ROW} AND NEW.trust<>'unreviewed'
  BEGIN SELECT RAISE(ABORT, 'AI findings start unreviewed'); END;
CREATE TRIGGER IF NOT EXISTS trust4_label BEFORE INSERT ON finding WHEN {_BAD_ROW}
  BEGIN SELECT RAISE(ABORT, 'this kind of finding cannot have that label'); END;
CREATE TRIGGER IF NOT EXISTS trust4_replace BEFORE INSERT ON finding WHEN EXISTS(SELECT 1 FROM finding WHERE id=NEW.id OR (kind=NEW.kind AND key=NEW.key))
  BEGIN SELECT RAISE(ABORT, 'a finding is never replaced'); END;
CREATE TRIGGER IF NOT EXISTS trust4_relabel BEFORE UPDATE ON finding WHEN NEW.id<>OLD.id OR NEW.kind<>OLD.kind OR NEW.key<>OLD.key OR NEW.nature<>OLD.nature OR {_BAD_ROW}
  BEGIN SELECT RAISE(ABORT, 'what a finding is cannot be changed'); END;
CREATE TRIGGER IF NOT EXISTS trust4_update BEFORE UPDATE OF trust ON finding WHEN {_AI_ROW} AND NEW.trust='trusted' AND OLD.trust<>'trusted'
  BEGIN SELECT CASE WHEN dq_user_trust(NEW.id)<>1 THEN RAISE(ABORT, 'only your Trust button can trust an AI finding') END; END;
CREATE TRIGGER IF NOT EXISTS trust4_text BEFORE UPDATE ON finding WHEN {_AI_ROW} AND NEW.trust='trusted' AND (NEW.title<>OLD.title OR NEW.body<>OLD.body)
  BEGIN SELECT RAISE(ABORT, 'a trusted text cannot be changed: it must go back to unreviewed first'); END;
CREATE TRIGGER IF NOT EXISTS trust4_decision BEFORE INSERT ON decision WHEN lower(trim(NEW.action))='trust'
  BEGIN SELECT CASE WHEN dq_user_trust(NEW.finding_id)<>1 THEN RAISE(ABORT, 'only your Trust button can record an approval') END; END;
DROP TRIGGER IF EXISTS no_auto_trust;
DROP TRIGGER IF EXISTS no_auto_trust3;
"""
_click = threading.local()                                     # .id = the finding YOU are trusting right now


def _check_trust(c):
    """AI findings marked trusted whose last trust decision is not yours (the rules were removed from outside): back to unreviewed."""
    for r in c.execute("SELECT id,kind,key,title,nature FROM finding WHERE trust='trusted'").fetchall():
        if NATURE.get(r["kind"], "hypothesis") not in AI:
            continue
        d = c.execute("SELECT action FROM decision WHERE finding_id=? AND action IN ('trust','untrust') ORDER BY id DESC LIMIT 1", (r["id"],)).fetchone()
        if not d or d["action"] != "trust":
            c.execute("UPDATE finding SET trust='unreviewed' WHERE id=?", (r["id"],))
            audit(c, "app", "trust taken back (no approval by you on record)", f"{r['kind']}:{r['key']}", r["title"])
            log.warning("Intelligence Memory: trust without your approval taken back (%s)", r["key"])


NEW_COLUMNS = {"finding": ("nature TEXT NOT NULL DEFAULT 'interpretation'", "trust TEXT NOT NULL DEFAULT 'unreviewed'", "confidence TEXT", "origin TEXT"),
               "revision": ("source TEXT", "source_url TEXT", "trust TEXT", "confidence TEXT")}


def _migrate(c):
    """1 -> 2: adds columns, changes no text. 3 -> 4: stricter trust rules (GUARDS); no row is changed."""
    for t, cols in NEW_COLUMNS.items():
        have = {r[1] for r in c.execute(f"PRAGMA table_info({t})")}
        for x in cols:
            if x.split()[0] not in have:
                c.execute(f"ALTER TABLE {t} ADD COLUMN {x}")


def confidence(kind: str, body: dict) -> str:
    if body.get("confidence"):
        return body["confidence"]
    if kind == "game":
        return "High" if (body.get("now") or {}).get("rank") else "Medium"      # High = in Steam's most-played chart
    return "Medium" if kind == "niche" else "High" if kind == "channel" else "Low"


@contextmanager
def db():
    """One short transaction: all of it is saved, or none of it."""
    with _lock:
        DB.parent.mkdir(parents=True, exist_ok=True)
        c = sqlite3.connect(DB, timeout=20)
        c.row_factory = sqlite3.Row
        try:
            c.execute("PRAGMA foreign_keys=ON")
            c.create_function("dq_user_trust", 1, lambda i: int(i is not None and getattr(_click, "id", None) == i))
            if str(DB) not in _ready:
                c.execute("PRAGMA journal_mode=WAL")
                c.executescript(SCHEMA)
                _migrate(c)
                c.executescript("BEGIN IMMEDIATE;" + GUARDS + "COMMIT;")
                with c:
                    _check_trust(c)
                _ready.add(str(DB))
            with c:
                yield c
        finally:
            c.close()


def _d(r) -> dict:
    d = dict(r)
    for k in ("body", "value"):
        if isinstance(d.get(k), str):
            d[k] = json.loads(d[k])
    return d


def _j(x) -> str:
    return json.dumps(x, ensure_ascii=False, sort_keys=True)


def audit(c, who: str, action: str, target: str = "", detail: str = ""):
    c.execute("INSERT INTO audit(at, who, action, target, detail) VALUES(?,?,?,?,?)", (time.time(), who, action, target, detail[:500]))


# ------------------------------------------------------------------ findings
def learn(kind: str, key: str, title: str, body: dict, provider: str = "app", source: str = "", url: str = "") -> int:
    """New knowledge, or a newer version of something known (the old version is kept). Your own status stays."""
    now, b, nat, conf = time.time(), _j(body), NATURE[kind], confidence(kind, body)
    with db() as c:
        old = c.execute("SELECT * FROM finding WHERE kind=? AND key=?", (kind, key)).fetchone()
        if not old:
            i = c.execute("INSERT INTO finding(kind,key,title,body,first_seen,last_seen,provider,version,source,source_url,nature,trust,confidence) "
                          "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)", (kind, key, title, b, now, now, provider, VERSION, source, url, nat,
                                                                "unreviewed" if nat in AI else "trusted", conf)).lastrowid
            audit(c, provider, "learned", f"{kind}:{key}", title)
            return i
        if old["body"] != b or old["title"] != title:
            c.execute("INSERT INTO revision(finding_id,at,title,body,provider,version,source,source_url,trust,confidence) VALUES(?,?,?,?,?,?,?,?,?,?)",
                      [old[k] for k in ("id", "last_seen", "title", "body", "provider", "version", "source", "source_url", "trust", "confidence")])
            audit(c, provider, "updated", f"{kind}:{key}", title)
            if nat in AI and old["trust"] == "trusted":                    # you trusted the OLD text
                c.execute("UPDATE finding SET trust='unreviewed' WHERE id=?", (old["id"],))
                audit(c, "app", "back to unreviewed (the AI changed it)", f"{kind}:{key}", title)
        c.execute("UPDATE finding SET title=?, body=?, confidence=?, last_seen=?, provider=?, version=?, source=COALESCE(NULLIF(?,''),source), "
                  "source_url=COALESCE(NULLIF(?,''),source_url) WHERE id=?", (title, b, conf, now, provider, VERSION, source, url, old["id"]))
        return old["id"]


def findings(kind: str | None = None, status: str | None = "active", q: str = "", limit: int = 500) -> list[dict]:
    w, a = [], []
    if kind:
        w.append("kind=?"); a.append(kind)                                    # noqa: E702
    if status:
        w.append("status=?"); a.append(status)                                # noqa: E702
    if q:
        w.append("(title LIKE ? OR body LIKE ?)"); a += [f"%{q}%"] * 2         # noqa: E702
    with db() as c:
        return [_d(r) for r in c.execute("SELECT f.*, (SELECT COUNT(*) FROM revision r WHERE r.finding_id=f.id) AS versions FROM finding f"
                                         + (" WHERE " + " AND ".join(w) if w else "") + " ORDER BY last_seen DESC LIMIT ?", (*a, limit))]


def finding(i: int) -> dict | None:
    with db() as c:
        r = c.execute("SELECT * FROM finding WHERE id=?", (i,)).fetchone()
        if not r:
            return None
        return dict(_d(r), revisions=[_d(x) for x in c.execute("SELECT * FROM revision WHERE finding_id=? ORDER BY id DESC", (i,))],
                    decisions=[dict(x) for x in c.execute("SELECT * FROM decision WHERE finding_id=? ORDER BY id DESC", (i,))])


ACTIONS = {"trust": ("trust", "trusted"), "untrust": ("trust", "unreviewed"), "save": ("saved", 1), "unsave": ("saved", 0), "dismiss": ("status", "archived"), "restore": ("status", "active"),
           "accept": (None, None), "reject": ("status", "archived"), "follow": (None, None), "unfollow": (None, None), "note": (None, None)}


def approve(i: int, note: str = "") -> dict:
    """YOUR click on Trust. Only the page's Trust button (server.py) may call this; research and AI code must not."""
    _click.id = i
    try:
        return _decide(i, "trust", note)
    finally:
        _click.id = None


def decide(i: int, action: str, note: str = "") -> dict:
    if action == "trust":
        raise PermissionError("Trust needs your own click (approve)")
    return _decide(i, action, note)


def _decide(i: int, action: str, note: str) -> dict:
    col, val = ACTIONS[action]
    with db() as c:
        f = c.execute("SELECT * FROM finding WHERE id=?", (i,)).fetchone()
        if not f:
            raise KeyError(i)
        if col:
            c.execute(f"UPDATE finding SET {col}=? WHERE id=?", (val, i))
        c.execute("INSERT INTO decision(at,finding_id,action,note) VALUES(?,?,?,?)", (time.time(), i, action, note[:1000]))
        audit(c, "you", action, f"{f['kind']}:{f['key']}", note)
    protect()
    return finding(i)


def keep_public(kind: str, key: str, value: dict):
    """Another channel's public YouTube text: 30 days, then it goes (purge_youtube)."""
    with db() as c:
        c.execute("INSERT OR REPLACE INTO youtube_public(kind,key,value,fetched,expires) VALUES(?,?,?,?,?)",
                  (kind, key, _j(value), time.time(), time.time() + 30 * 86400))


def insights(areas: tuple[str, ...], game: str = "", n: int = 4) -> list[dict]:
    """The one door through which captions, clips and ideas read studied videos: tips YOU trusted and tips that did better on your own
    clips (learning.winners), same game first. Never raises."""
    if not DB.exists():
        return []
    try:
        from . import learning
        g, won = game.lower(), learning.winners()
        al = [f for f in findings("video_tip", limit=5000) if (f["trust"] == "trusted" or f["id"] in won) and f["body"]["area"] in areas]
        return sorted(al, key=lambda f: (not g or f["body"]["game"].lower() != g, -f["last_seen"]))[:n]
    except Exception as e:  # noqa: BLE001
        log.warning("Insights not read: %s", str(e)[:120])
        return []


def keep_record(job: str, provider: str, question: str, answer: dict):
    with db() as c:
        c.execute("INSERT INTO record(at,job,provider,question,answer) VALUES(?,?,?,?,?)", (time.time(), job, provider, question, _j(answer)))


def records(limit: int = 60) -> list[dict]:
    with db() as c:
        return [dict(r) for r in c.execute("SELECT * FROM record ORDER BY id DESC LIMIT ?", (limit,))]


def import_research(path: Path, origin: str) -> dict:
    """Copies findings and measurements of another research database in, with their original dates. The file is only read.
    AI findings arrive unreviewed. Things already known are left alone, so running it twice changes nothing."""
    src = sqlite3.connect(f"file:{Path(path).as_posix()}?mode=ro&immutable=1", uri=True)
    src.row_factory = sqlite3.Row
    n = {"finding": 0, "observation": 0}
    try:
        with db() as c:
            for r in src.execute("SELECT * FROM finding"):
                nat = NATURE[r["kind"]]
                if c.execute("SELECT 1 FROM finding WHERE kind=? AND key=?", (r["kind"], r["key"])).fetchone():
                    continue
                k = c.execute("INSERT OR IGNORE INTO finding(kind,key,title,body,first_seen,last_seen,provider,version,source,source_url,nature,trust,confidence,origin) "
                              "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                              (*[r[x] for x in ("kind", "key", "title", "body", "first_seen", "last_seen", "provider", "version", "source", "source_url")],
                               nat, "unreviewed" if nat in AI else "trusted", confidence(r["kind"], json.loads(r["body"])), origin)).rowcount
                n["finding"] += k
                if k:
                    audit(c, "app", "imported", f"{r['kind']}:{r['key']}", f"{r['title']} ({origin})")
            for r in src.execute("SELECT * FROM observation"):
                n["observation"] += c.execute("INSERT OR IGNORE INTO observation(kind,key,at,slot,value,source,source_url) VALUES(?,?,?,?,?,?,?)",
                                              [r[x] for x in ("kind", "key", "at", "slot", "value", "source", "source_url")]).rowcount
    finally:
        src.close()
    return n


# ------------------------------------------------------------------ measurements
def observe(kind: str, rows: list[tuple[str, dict]], source: str, url: str = "", slot: str | None = None, at: float | None = None) -> int:
    """Adds dated measurements [(key, value)]. The same thing in the same slot (default: the day) is stored once."""
    at = at or time.time()
    slot = slot or time.strftime("%Y-%m-%d", time.localtime(at))
    with db() as c:
        n = c.total_changes
        c.executemany("INSERT OR IGNORE INTO observation(kind,key,at,slot,value,source,source_url) VALUES(?,?,?,?,?,?,?)",
                      [(kind, k, at, slot, _j(v), source, url) for k, v in rows])
        return c.total_changes - n


def observations(kind: str, key: str | None = None, since: float = 0, limit: int = 20000) -> list[dict]:
    with db() as c:
        return [_d(r) for r in c.execute("SELECT * FROM (SELECT * FROM observation WHERE kind=? AND at>=?" + (" AND key=?" if key else "")
                                         + " ORDER BY at DESC LIMIT ?) ORDER BY at", (kind, since, *([key] if key else []), limit))]


# ------------------------------------------------------------------ runs, counts, backup
def ran(job: str, ok: bool, detail: str = ""):
    with db() as c:
        c.execute("INSERT INTO run(job,at,ok,detail) VALUES(?,?,?,?)", (job, time.time(), int(ok), detail[:500]))


def runs() -> dict:
    """Per job: last run, last good run."""
    with db() as c:
        out = {}
        for r in c.execute("SELECT * FROM run WHERE id IN (SELECT MAX(id) FROM run GROUP BY job)"):
            g = c.execute("SELECT MAX(at) m FROM run WHERE job=? AND ok=1", (r["job"],)).fetchone()["m"]
            out[r["job"]] = dict(at=r["at"], ok=bool(r["ok"]), detail=r["detail"], last_ok=g)
        return out


def last_runs(limit: int = 60) -> list[dict]:
    with db() as c:
        return [dict(r) for r in c.execute("SELECT * FROM run ORDER BY id DESC LIMIT ?", (limit,))]


def counts() -> dict:
    with db() as c:
        return {t: c.execute(f"SELECT COUNT(*) n FROM {t}").fetchone()["n"] for t in ("finding", "revision", "observation", "decision", "run", "audit", "record")}


def history(limit: int = 200) -> list[dict]:
    with db() as c:
        return [dict(r) for r in c.execute("SELECT * FROM audit ORDER BY id DESC LIMIT ?", (limit,))]


def backup(force: bool = False) -> Path | None:
    """A complete, checked copy, once a day."""
    if not DB.exists():
        return None
    BACKUPS.mkdir(parents=True, exist_ok=True)
    f = BACKUPS / time.strftime("intelligence-%Y%m%d.db" if not force else "intelligence-%Y%m%d-%H%M%S.db")
    if f.exists():
        return f
    tmp = f.with_suffix(".tmp")
    with _lock:
        a, b = sqlite3.connect(DB), sqlite3.connect(tmp)
        try:
            a.backup(b)
            good = b.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        finally:
            a.close()
            b.close()
    if not good:
        tmp.unlink(missing_ok=True)
        log.error("Intelligence Memory: the backup did not pass its check - older backups are kept")
        return None
    tmp.replace(f)
    for old in sorted(BACKUPS.glob("intelligence-*.db"), key=lambda p: p.stat().st_mtime)[:-KEEP_BACKUPS]:
        old.unlink(missing_ok=True)
    return f


def protect() -> bool:
    """A checked copy right after something important: current/latest.db (the one before it: current/previous.db).
    A copy that fails its check, or holds less history than the last one, never replaces it. Never raises: your click is saved anyway.
    The daily backups and how long they are kept are not touched."""
    d = BACKUPS / "current"
    new, last, prev = d / "new.tmp", d / "latest.db", d / "previous.db"
    size = lambda c: [c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("finding", "revision", "decision", "run", "audit", "record")]  # noqa: E731
    try:
        with _lock:
            d.mkdir(parents=True, exist_ok=True)
            new.unlink(missing_ok=True)
            a, b = sqlite3.connect(DB, timeout=20), sqlite3.connect(new)
            try:
                a.backup(b)
                if b.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise RuntimeError("the copy did not pass its check")
                n = size(b)
            finally:
                a.close()
                b.close()
            if last.exists():
                o = sqlite3.connect(last)
                try:
                    was = size(o)
                except sqlite3.Error:
                    was = None                                         # the old copy is damaged: the good new one takes over
                finally:
                    o.close()
                if was and any(x < y for x, y in zip(n, was)):
                    raise RuntimeError("the memory holds less history than the last copy")
                if was:
                    last.replace(prev)
            new.replace(last)
        return True
    except Exception as e:  # noqa: BLE001
        log.error("Intelligence Memory: safety copy failed (%s). Older copies are kept", str(e)[:160])
        try:
            from .core import STATE
            STATE.event("Intelligence Memory: the safety copy failed. Older copies are kept", "ai_error")
        except Exception:  # noqa: BLE001
            pass
        return False


def purge_youtube(everything: bool = False) -> int:
    """YouTube's rules: public data of other channels goes when it expires; `everything` also removes your own stored
    YouTube numbers (only when YOU ask). Findings, decisions and all other history stay."""
    with db() as c:
        n = c.execute("DELETE FROM youtube_public" + ("" if everything else " WHERE expires<?"), () if everything else (time.time(),)).rowcount
        if everything:
            n += c.execute("DELETE FROM observation WHERE source LIKE 'youtube%'").rowcount
        if n:
            audit(c, "you" if everything else "app", "removed stored YouTube data", "", f"{n} rows")
        return n
