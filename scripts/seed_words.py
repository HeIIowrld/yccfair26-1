import os
import sqlite3
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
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
DB_PATH = Path(os.getenv("SQLITE_PATH", env.get("SQLITE_PATH", str(BASE_DIR / "dongbak.db")))).resolve()


def normalize_word(word: str) -> str:
    return (word or "").strip().lower()


def load_words(path: Path) -> list[str]:
    words = []
    for line in path.read_text(encoding="utf-8").splitlines():
        w = normalize_word(line)
        if not w or w.startswith("#"):
            continue
        words.append(w)
    return list(dict.fromkeys(words))


def main():
    input_path = Path(sys.argv[1]) if len(sys.argv) > 1 else BASE_DIR / "data" / "words_ko.txt"
    if not input_path.exists():
        raise FileNotFoundError(f"Word file not found: {input_path}")

    words = load_words(input_path)
    if not words:
        raise ValueError("No words to seed")

    conn = sqlite3.connect(DB_PATH)
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("BEGIN")

        for w in words:
            conn.execute(
                "INSERT OR IGNORE INTO words (word, normalized_word) VALUES (?, ?)",
                (w, w),
            )

        gs = conn.execute("SELECT id FROM game_state WHERE id = 1").fetchone()
        if gs is None:
            first = conn.execute(
                "SELECT id FROM words WHERE is_active = 1 ORDER BY id ASC LIMIT 1"
            ).fetchone()
            if first is None:
                raise RuntimeError("No active words found")

            conn.execute("INSERT INTO game_state (id, current_word_id) VALUES (1, ?)", (first[0],))
            conn.execute(
                "INSERT OR IGNORE INTO rounds (round_no, word_id) VALUES (1, ?)",
                (first[0],),
            )

        conn.commit()
        print(f"Seeded/checked {len(words)} words from {input_path}")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
