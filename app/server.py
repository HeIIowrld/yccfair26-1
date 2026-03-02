import json
import os
import queue
import sqlite3
import threading
import time
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

BASE_DIR = Path(__file__).resolve().parent.parent
PUBLIC_DIR = BASE_DIR / "public"
ENV_PATH = BASE_DIR / ".env"


def load_env(path: Path) -> dict[str, str]:
    env = {}
    if not path.exists():
        return env
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        env[k.strip()] = v.strip()
    return env


env = load_env(ENV_PATH)
PORT = int(os.getenv("PORT", env.get("PORT", "8080")))
SQLITE_PATH = os.getenv("SQLITE_PATH", env.get("SQLITE_PATH", str(BASE_DIR / "dongbak.db")))
NEXT_WORD_STRATEGY = os.getenv("NEXT_WORD_STRATEGY", env.get("NEXT_WORD_STRATEGY", "sequential")).strip().lower()

DB_LOCK = threading.Lock()
SSE_CLIENTS: set[queue.Queue[str]] = set()
SSE_LOCK = threading.Lock()


def normalize_word(value: str) -> str:
    return (value or "").strip().lower()


def bigrams(word: str) -> set[str]:
    w = normalize_word(word)
    if len(w) < 2:
        return {w}
    return {w[i : i + 2] for i in range(len(w) - 1)}


def jaccard_similarity(a: str, b: str) -> float:
    sa = bigrams(a)
    sb = bigrams(b)
    inter = len(sa.intersection(sb))
    union = len(sa.union(sb))
    return 0.0 if union == 0 else inter / union


def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(SQLITE_PATH, timeout=10, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def get_current_state(conn: sqlite3.Connection) -> sqlite3.Row:
    row = conn.execute(
        """
        SELECT gs.round_no,
               gs.started_at,
               gs.current_word_id,
               w.word,
               length(w.word) AS answer_length
        FROM game_state gs
        JOIN words w ON w.id = gs.current_word_id
        WHERE gs.id = 1
        """
    ).fetchone()
    if row is None:
        raise RuntimeError("game_state is not initialized. run scripts/init_db.py first.")
    return row


def pick_next_word_id(conn: sqlite3.Connection, current_word_id: int) -> int | None:
    if NEXT_WORD_STRATEGY == "random":
        row = conn.execute(
            """
            SELECT id FROM words
            WHERE is_active = 1 AND id <> ?
            ORDER BY random() LIMIT 1
            """,
            (current_word_id,),
        ).fetchone()
        return int(row["id"]) if row else None

    row = conn.execute(
        """
        SELECT id FROM words
        WHERE is_active = 1 AND id > ?
        ORDER BY id ASC LIMIT 1
        """,
        (current_word_id,),
    ).fetchone()
    if row:
        return int(row["id"])

    row = conn.execute(
        "SELECT id FROM words WHERE is_active = 1 ORDER BY id ASC LIMIT 1"
    ).fetchone()
    return int(row["id"]) if row else None


def broadcast_event(event: str, payload: dict):
    message = f"event: {event}\\ndata: {json.dumps(payload, ensure_ascii=False)}\\n\\n"
    dead = []
    with SSE_LOCK:
        for q in SSE_CLIENTS:
            try:
                q.put_nowait(message)
            except queue.Full:
                dead.append(q)
        for q in dead:
            SSE_CLIENTS.discard(q)


def json_bytes(data: dict) -> bytes:
    return json.dumps(data, ensure_ascii=False).encode("utf-8")


def build_leaderboard_payload(conn: sqlite3.Connection) -> dict:
    round_row = conn.execute("SELECT round_no FROM game_state WHERE id = 1").fetchone()
    current_round = int(round_row["round_no"]) if round_row else 1

    overall_rows = conn.execute(
        """
        SELECT solved_by AS user_id, COUNT(*) AS clears
        FROM rounds
        WHERE solved_by IS NOT NULL
        GROUP BY solved_by
        ORDER BY clears DESC, solved_by ASC
        LIMIT 20
        """
    ).fetchall()

    current_rows = conn.execute(
        """
        SELECT user_id,
               MAX(score) AS best_score,
               MAX(created_at) AS last_at
        FROM guesses
        WHERE round_no = ?
        GROUP BY user_id
        ORDER BY best_score DESC, last_at ASC, user_id ASC
        LIMIT 20
        """,
        (current_round,),
    ).fetchall()

    return {
        "roundNo": current_round,
        "current": [
            {
                "userId": row["user_id"],
                "bestScore": round(float(row["best_score"]), 4),
                "lastAt": row["last_at"],
            }
            for row in current_rows
        ],
        "overall": [
            {
                "userId": row["user_id"],
                "clears": int(row["clears"]),
            }
            for row in overall_rows
        ],
    }


class Handler(BaseHTTPRequestHandler):
    server_version = "DongbakGgomantle/0.2"

    def log_message(self, fmt, *args):
        return

    def _send_json(self, status: int, payload: dict, send_body: bool = True):
        body = json_bytes(payload)
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if send_body:
            self.wfile.write(body)

    def _serve_file(self, path: Path, content_type: str, send_body: bool = True):
        if not path.exists() or not path.is_file():
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        data = path.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if send_body:
            self.wfile.write(data)

    def do_HEAD(self):
        parsed = urlparse(self.path)
        route = parsed.path

        if route == "/":
            self._serve_file(PUBLIC_DIR / "index.html", "text/html; charset=utf-8", send_body=False)
            return

        if route.startswith("/assets/"):
            rel = route.removeprefix("/assets/")
            file_path = (PUBLIC_DIR / "assets" / rel).resolve()
            assets_root = (PUBLIC_DIR / "assets").resolve()
            if not str(file_path).startswith(str(assets_root)):
                self.send_error(HTTPStatus.FORBIDDEN)
                return
            if file_path.suffix.lower() == ".png":
                ctype = "image/png"
            else:
                ctype = "application/octet-stream"
            self._serve_file(file_path, ctype, send_body=False)
            return

        if route == "/health":
            try:
                conn = get_conn()
                conn.execute("SELECT 1")
                conn.close()
                self._send_json(HTTPStatus.OK, {"ok": True}, send_body=False)
            except Exception as e:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": str(e)}, send_body=False)
            return

        if route == "/api/state":
            try:
                conn = get_conn()
                row = get_current_state(conn)
                conn.close()
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "roundNo": int(row["round_no"]),
                        "startedAt": row["started_at"],
                        "answerLength": int(row["answer_length"]),
                        "hint": f"{int(row['answer_length'])}글자",
                    },
                    send_body=False,
                )
            except Exception as e:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(e)}, send_body=False)
            return

        if route == "/api/leaderboard":
            try:
                conn = get_conn()
                payload = build_leaderboard_payload(conn)
                conn.close()
                self._send_json(
                    HTTPStatus.OK,
                    payload,
                    send_body=False,
                )
            except Exception as e:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(e)}, send_body=False)
            return

        self.send_error(HTTPStatus.NOT_FOUND)

    def do_GET(self):
        parsed = urlparse(self.path)
        route = parsed.path

        if route == "/":
            self._serve_file(PUBLIC_DIR / "index.html", "text/html; charset=utf-8")
            return

        if route == "/health":
            try:
                conn = get_conn()
                conn.execute("SELECT 1")
                conn.close()
                self._send_json(HTTPStatus.OK, {"ok": True})
            except Exception as e:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": str(e)})
            return

        if route.startswith("/assets/"):
            rel = route.removeprefix("/assets/")
            file_path = (PUBLIC_DIR / "assets" / rel).resolve()
            assets_root = (PUBLIC_DIR / "assets").resolve()
            if not str(file_path).startswith(str(assets_root)):
                self.send_error(HTTPStatus.FORBIDDEN)
                return
            if file_path.suffix.lower() == ".png":
                ctype = "image/png"
            else:
                ctype = "application/octet-stream"
            self._serve_file(file_path, ctype)
            return

        if route == "/api/state":
            try:
                conn = get_conn()
                row = get_current_state(conn)
                conn.close()
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "roundNo": int(row["round_no"]),
                        "startedAt": row["started_at"],
                        "answerLength": int(row["answer_length"]),
                        "hint": f"{int(row['answer_length'])}글자",
                    },
                )
            except Exception as e:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(e)})
            return

        if route == "/api/leaderboard":
            try:
                conn = get_conn()
                payload = build_leaderboard_payload(conn)
                conn.close()
                self._send_json(HTTPStatus.OK, payload)
            except Exception as e:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(e)})
            return

        if route == "/api/stream":
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "keep-alive")
            self.end_headers()

            q: queue.Queue[str] = queue.Queue(maxsize=200)
            with SSE_LOCK:
                SSE_CLIENTS.add(q)

            try:
                self.wfile.write(b"event: connected\\ndata: {\"ok\":true}\\n\\n")
                self.wfile.flush()
                while True:
                    try:
                        msg = q.get(timeout=15)
                        self.wfile.write(msg.encode("utf-8"))
                        self.wfile.flush()
                    except queue.Empty:
                        self.wfile.write(b": keepalive\\n\\n")
                        self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                pass
            finally:
                with SSE_LOCK:
                    SSE_CLIENTS.discard(q)
            return

        self.send_error(HTTPStatus.NOT_FOUND)

    def do_POST(self):
        parsed = urlparse(self.path)
        route = parsed.path

        if route != "/api/guess":
            self.send_error(HTTPStatus.NOT_FOUND)
            return

        length = int(self.headers.get("Content-Length", "0"))
        try:
            raw = self.rfile.read(length)
            body = json.loads(raw.decode("utf-8"))
        except Exception:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "invalid json"})
            return

        user_id = normalize_word(body.get("userId", ""))
        guess = normalize_word(body.get("guess", ""))

        if not user_id or not guess:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "userId and guess are required"})
            return

        try:
            with DB_LOCK:
                conn = get_conn()
                current = get_current_state(conn)
                score = 1.0 if guess == normalize_word(current["word"]) else max(
                    0.0, min(0.9999, jaccard_similarity(guess, current["word"]))
                )
                is_correct = int(guess == normalize_word(current["word"]))

                conn.execute(
                    """
                    INSERT INTO guesses (round_no, user_id, guess, normalized_guess, score, is_correct)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (int(current["round_no"]), user_id, guess, guess, float(score), is_correct),
                )

                if not is_correct:
                    conn.close()
                    self._send_json(
                        HTTPStatus.OK,
                        {"correct": False, "roundNo": int(current["round_no"]), "score": float(score)},
                    )
                    return

                conn.execute("BEGIN IMMEDIATE")
                locked = conn.execute(
                    """
                    SELECT gs.round_no, gs.current_word_id, w.word
                    FROM game_state gs
                    JOIN words w ON w.id = gs.current_word_id
                    WHERE gs.id = 1
                    """
                ).fetchone()

                if locked is None or normalize_word(locked["word"]) != guess:
                    conn.rollback()
                    conn.close()
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "correct": False,
                            "reason": "already-advanced",
                            "roundNo": int(locked["round_no"]) if locked else int(current["round_no"]),
                            "score": float(score),
                        },
                    )
                    return

                solved_at = datetime.now(timezone.utc).isoformat()
                next_word_id = pick_next_word_id(conn, int(locked["current_word_id"]))
                if next_word_id is None:
                    conn.rollback()
                    conn.close()
                    self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "No active words for next round"})
                    return

                conn.execute(
                    """
                    UPDATE rounds
                    SET solved_by = ?, solved_at = ?
                    WHERE round_no = ?
                    """,
                    (user_id, solved_at, int(locked["round_no"])),
                )
                conn.execute(
                    """
                    UPDATE game_state
                    SET current_word_id = ?,
                        round_no = round_no + 1,
                        started_at = ?,
                        solved_at = NULL,
                        solved_by = NULL,
                        updated_at = ?
                    WHERE id = 1
                    """,
                    (next_word_id, solved_at, solved_at),
                )

                next_state = conn.execute(
                    """
                    SELECT gs.round_no, gs.started_at, w.id AS word_id, w.word, length(w.word) AS answer_length
                    FROM game_state gs
                    JOIN words w ON w.id = gs.current_word_id
                    WHERE gs.id = 1
                    """
                ).fetchone()

                conn.execute(
                    "INSERT OR IGNORE INTO rounds (round_no, word_id) VALUES (?, ?)",
                    (int(next_state["round_no"]), int(next_state["word_id"])),
                )
                conn.commit()
                conn.close()

            broadcast_event(
                "round_changed",
                {
                    "roundNo": int(next_state["round_no"]),
                    "startedAt": next_state["started_at"],
                    "answerLength": int(next_state["answer_length"]),
                    "solvedBy": user_id,
                    "previousRound": int(locked["round_no"]),
                },
            )

            self._send_json(
                HTTPStatus.OK,
                {
                    "correct": True,
                    "score": 1,
                    "solvedBy": user_id,
                    "previousRound": int(locked["round_no"]),
                    "nextRoundNo": int(next_state["round_no"]),
                    "nextHint": f"{int(next_state['answer_length'])}글자",
                },
            )
        except Exception as e:
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(e)})


def main():
    Path(SQLITE_PATH).resolve().parent.mkdir(parents=True, exist_ok=True)
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print(f"dongbak server listening on :{PORT}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
