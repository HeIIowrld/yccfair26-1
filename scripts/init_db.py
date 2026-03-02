import os
import sqlite3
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


def run_sql_file(conn: sqlite3.Connection, path: Path):
    sql = path.read_text(encoding="utf-8")
    conn.executescript(sql)


def main():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    try:
        run_sql_file(conn, BASE_DIR / "sql" / "001_init.sql")
        run_sql_file(conn, BASE_DIR / "sql" / "002_seed_core.sql")
        conn.commit()
        print(f"Initialized DB: {DB_PATH}")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
