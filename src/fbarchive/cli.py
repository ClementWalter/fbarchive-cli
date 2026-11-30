"""Command-line interface: import exports, search, read threads and serve the web UI."""

import logging
import os
import subprocess
import sys
import time
import urllib.request
import webbrowser
from datetime import datetime
from pathlib import Path

import click
import orjson

from fbarchive import search as s
from fbarchive.db import connect, default_db_path
from fbarchive.discover import discover
from fbarchive.importers import facebook
from fbarchive.indexer import Indexer

log = logging.getLogger("fbarchive")


def _fmt_ts(ms: int | None) -> str:
    return datetime.fromtimestamp(ms / 1000).strftime("%Y-%m-%d %H:%M") if ms else "????-??-??"


def _highlight(text: str) -> str:
    return (
        text.replace(s.HL_START, click.style("", fg="yellow", bold=True, reset=False))
        .replace(s.HL_END, click.style("", reset=True))
        .replace("\n", " ")
    )


@click.group(
    epilog=(
        "\b\n"
        "Examples:\n"
        "  fbarchive stats\n"
        '  fbarchive search "appart lyon" --with Marie --since 2019\n'
        "  fbarchive threads --limit 5\n"
        "  fbarchive serve --open"
    )
)
@click.option(
    "--db",
    "db_path",
    type=click.Path(path_type=Path),
    default=default_db_path,
    show_default="$FBARCHIVE_DB or ~/.local/share/fbarchive/archive.db",
    help="SQLite index location.",
)
@click.option("-v", "--verbose", is_flag=True)
@click.pass_context
def main(ctx: click.Context, db_path: Path, verbose: bool) -> None:
    """Fast local search over your Facebook data export."""
    logging.basicConfig(
        stream=sys.stderr,
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(levelname)s %(message)s",
    )
    ctx.obj = db_path


@main.command(
    "import",
    epilog=(
        "\b\n"
        "Examples:\n"
        "  fbarchive import\n"
        "  fbarchive import ~/Drive/meta-2026-Sep-09 --json\n"
        "  fbarchive import ~/Drive/facebook-someone-2026-09-09"
    ),
)
@click.argument("paths", nargs=-1, type=click.Path(exists=True, path_type=Path))
@click.option("--json", "as_json", is_flag=True, help="Machine-readable summary.")
@click.pass_obj
def import_(db_path: Path, paths: tuple[Path, ...], as_json: bool) -> None:
    """Index one or more exports. Safe to re-run: already-known items are skipped.

    Each PATH is an export root or a folder holding several `facebook-*` exports.
    Without PATH: the folder in $FBARCHIVE_EXPORT, else every export found in
    Google Drive for Desktop (~/Library/CloudStorage/GoogleDrive-*) and ~/Downloads.
    """
    sources = list(paths) or discover()
    conn = connect(db_path)
    ix = Indexer(conn)
    rows = []
    for path in sources:
        for root in facebook.find_exports(path.resolve()):
            log.info("importing %s", root)
            st = ix.ingest(facebook.PLATFORM, root, facebook.iter_export(root))
            rows.append(
                {
                    "export": str(root),
                    "items": st.items_seen,
                    "new_items": st.items_new,
                    "threads": st.threads,
                    "new_media": st.media_new,
                    "seconds": round(st.seconds, 1),
                }
            )
    ix.finalize()
    if as_json:
        click.echo(orjson.dumps({"db": str(db_path), "exports": rows}).decode())
        return
    for r in rows:
        click.echo(
            f"{r['export']}: {r['items']} items ({r['new_items']} new), {r['threads']} threads, "
            f"{r['new_media']} new media in {r['seconds']}s"
        )
    click.echo(f"index ready at {db_path}")


def _read_db(db_path: Path):
    """Read-only connection; a missing index is an error naming the import step."""
    if not db_path.exists():
        raise click.ClickException(
            f"no index at {db_path}; import your Facebook export first (`fbarchive import`)"
        )
    return connect(db_path, readonly=True)


def _filters(conn, q, kind, author, with_, thread, since, until) -> s.Filters:
    def ids(name: str | None) -> list[int]:
        if not name:
            return []
        found = s.resolve_people(conn, name)
        if not found:
            raise click.BadParameter(f"no person matching {name!r}")
        return found

    return s.Filters(
        q=q,
        kinds=list(kind),
        author_ids=ids(author),
        with_ids=ids(with_),
        thread_id=thread,
        since=s.parse_date(since),
        until=s.parse_date(until, end=True),
    )


@main.command(
    "search",
    epilog=(
        "\b\n"
        "Examples:\n"
        '  fbarchive search "appart lyon" --with Marie --since 2019 --until 2020\n'
        "  fbarchive search -k post --since 2015 --until 2015 --sort old\n"
        "  fbarchive search anniversaire --from Paul --json"
    ),
)
@click.argument("query", default="")
@click.option("-k", "--kind", multiple=True, help="message, post, comment, photo, event, log...")
@click.option("--from", "author", help="Written by this person (name substring).")
@click.option("--with", "with_", help="In conversations with this person (name substring).")
@click.option("--thread", help="Restrict to one thread id.")
@click.option("--since", help="YYYY, YYYY-MM or YYYY-MM-DD.")
@click.option("--until", help="YYYY, YYYY-MM or YYYY-MM-DD (inclusive).")
@click.option("--sort", type=click.Choice(["rank", "new", "old"]), default="rank")
@click.option("-n", "--limit", default=20, show_default=True)
@click.option("--json", "as_json", is_flag=True, help="Machine-readable output.")
@click.pass_obj
def search_cmd(db_path, query, kind, author, with_, thread, since, until, sort, limit, as_json):
    """Full-text search (accent-insensitive, last word is a prefix).

    FTS5 syntax is passed through when used: "exact phrase", a OR b, NEAR(a b), foo*.
    """
    conn = _read_db(db_path)
    f = _filters(conn, query, kind, author, with_, thread, since, until)
    res = s.search(conn, f, limit=limit, sort=sort)
    if as_json:
        click.echo(orjson.dumps(res).decode())
        return
    for it in res["items"]:
        where = it["thread_title"] or it["title"] or it["category"]
        who = f"{it['author']}: " if it["author"] else ""
        # The thread id is what `fbarchive thread` takes, with `--around <#id>`.
        tid = click.style(f" [{it['thread_id']}]", dim=True) if it["thread_id"] else ""
        click.echo(
            f"{click.style(_fmt_ts(it['ts']), fg='cyan')} "
            f"{click.style(it['kind'], fg='magenta')} #{it['id']} "
            f"{click.style(str(where), bold=True)}{tid}"
        )
        click.echo(f"    {who}{_highlight(it['snippet'] or '')}")
    click.echo(click.style(f"{res['total']} results", dim=True), err=True)


@main.command(
    "thread",
    epilog=(
        "\b\n"
        "Examples:\n"
        "  fbarchive thread fb:mariedupont_1234 -n 20\n"
        "  fbarchive thread fb:mariedupont_1234 --around 48213 --json"
    ),
)
@click.argument("thread_id")
@click.option("--around", type=int, help="Centre on this item id (from search output).")
@click.option("-n", default=40, show_default=True)
@click.option("--json", "as_json", is_flag=True)
@click.pass_obj
def thread_cmd(db_path, thread_id, around, n, as_json):
    """Print a conversation, the latest messages or around one item."""
    conn = _read_db(db_path)
    msgs = s.thread_window(conn, thread_id, around=around, n=n)
    if as_json:
        click.echo(orjson.dumps(msgs).decode())
        return
    for m in msgs:
        mark = click.style(">>", fg="yellow") if m["id"] == around else "  "
        body = m["body"] or m["meta"] or " ".join(f"[{x['mtype']}]" for x in m["media"])
        click.echo(
            f"{mark}{click.style(_fmt_ts(m['ts']), fg='cyan')} "
            f"{click.style(m['author'] or '?', bold=True)}: {body}"
        )


@main.command(
    "threads",
    epilog=(
        "\b\nExamples:\n  fbarchive threads --limit 2\n  fbarchive threads --with Marie --json"
    ),
)
@click.argument("query", default="")
@click.option("--with", "with_", help="Only threads including this person (name substring).")
@click.option("-n", "--limit", default=30, show_default=True)
@click.option("--json", "as_json", is_flag=True)
@click.pass_obj
def threads_cmd(db_path, query, with_, limit, as_json):
    """List conversations by recent activity (filter by title and/or participant)."""
    conn = _read_db(db_path)
    with_id = None
    if with_:
        found = s.resolve_people(conn, with_)
        if not found:
            raise click.BadParameter(f"no person matching {with_!r}")
        with_id = found[0]
    rows = s.list_threads(conn, q=query, with_id=with_id, limit=limit)
    if as_json:
        click.echo(orjson.dumps(rows).decode())
        return
    for t in rows:
        click.echo(
            f"{click.style(_fmt_ts(t['last_ts'])[:10], fg='cyan')} {t['n_items']:>6} msgs  "
            f"{click.style(t['title'], bold=True)} {click.style(t['id'], dim=True)}"
        )


@main.command(
    "people",
    epilog=("\b\nExamples:\n  fbarchive people marie\n  fbarchive people --limit 10 --json"),
)
@click.argument("query", default="")
@click.option("-n", "--limit", default=30, show_default=True)
@click.option("--json", "as_json", is_flag=True)
@click.pass_obj
def people_cmd(db_path, query, limit, as_json):
    """List people by activity (optionally filtered by name)."""
    conn = _read_db(db_path)
    rows = s.list_people(conn, q=query, limit=limit)
    if as_json:
        click.echo(orjson.dumps(rows).decode())
        return
    for p in rows:
        click.echo(f"{p['id']:>6} {p['n_items']:>7} msgs {p['n_threads']:>4} threads  {p['name']}")


@main.command("stats", epilog="\b\nExamples:\n  fbarchive stats")
@click.pass_obj
def stats_cmd(db_path):
    """Summary of what's indexed."""
    click.echo(orjson.dumps(s.stats(_read_db(db_path)), option=orjson.OPT_INDENT_2))


@main.command(
    "serve",
    epilog=("\b\nExamples:\n  fbarchive serve --open\n  fbarchive serve --port 8800"),
)
@click.option("--host", default="127.0.0.1", show_default=True)
@click.option("--port", default=8765, show_default=True)
@click.option("--open", "open_browser", is_flag=True, help="Open the UI in the browser.")
@click.pass_obj
def serve_cmd(db_path, host, port, open_browser):
    """Serve the web UI (search, threads, people, timeline, gallery)."""
    import uvicorn

    from fbarchive.server import create_app

    _read_db(db_path).close()
    thumbs = Path(os.environ.get("FBARCHIVE_THUMBS", db_path.parent / "thumbs"))
    app = create_app(db_path, thumbs)
    if open_browser:
        webbrowser.open(f"http://{host}:{port}/")
    uvicorn.run(app, host=host, port=port, log_level="warning")


def _viewer_up(url: str) -> bool:
    try:
        with urllib.request.urlopen(f"{url}api/stats", timeout=1) as resp:
            return resp.status == 200
    except OSError:
        return False


@main.command(
    "open",
    epilog=("\b\nExamples:\n  fbarchive open\n  fbarchive open --no-browser --port 8800"),
)
@click.option("--port", default=8765, show_default=True)
@click.option("--browser/--no-browser", default=True, help="Open the viewer in the browser.")
@click.pass_obj
def open_cmd(db_path, port, browser):
    """Start the web viewer in the background and print its URL; no terminal needed.

    Reuses a viewer already running on PORT. It stays up until you log out; its
    log is in ~/.cache/fbarchive-cli/viewer.log.
    """
    _read_db(db_path).close()
    url = f"http://127.0.0.1:{port}/"
    if not _viewer_up(url):
        log_path = Path.home() / ".cache" / "fbarchive-cli" / "viewer.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        # The package root goes on PYTHONPATH so the child imports this same checkout.
        pkg_root = str(Path(__file__).resolve().parent.parent)
        paths = [pkg_root, os.environ.get("PYTHONPATH", "")]
        env = {**os.environ, "PYTHONPATH": os.pathsep.join(p for p in paths if p)}
        with log_path.open("ab") as out:
            # Detached so the viewer outlives this command, which an MCP client waits on.
            subprocess.Popen(
                [sys.executable, "-m", "fbarchive.cli", "--db", str(db_path)]
                + ["serve", "--port", str(port)],
                stdin=subprocess.DEVNULL,
                stdout=out,
                stderr=out,
                env=env,
                start_new_session=True,
            )
        for _ in range(100):
            if _viewer_up(url):
                break
            time.sleep(0.1)
        else:
            raise click.ClickException(f"the viewer did not start; see {log_path}")
    if browser:
        webbrowser.open(url)
    click.echo(url)


if __name__ == "__main__":
    main()
