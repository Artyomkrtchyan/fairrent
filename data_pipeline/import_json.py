import argparse
import os
from pathlib import Path


def configure_database_url() -> None:
    try:
        from dotenv import load_dotenv
    except ImportError:
        pass
    else:
        script_dir = Path(__file__).resolve().parent
        for directory in (script_dir, *script_dir.parents):
            load_dotenv(directory / ".env", override=False)
            load_dotenv(directory / ".env.txt", override=False)

    if os.environ.get("DATABASE_URL"):
        return

    host = os.environ.get("PGHOST") or os.environ.get("DB_HOST")
    database = os.environ.get("PGDATABASE") or os.environ.get("DB_NAME")
    username = os.environ.get("PGUSER") or os.environ.get("DB_USER")
    password = os.environ.get("PGPASSWORD") or os.environ.get("DB_PASSWORD")
    port = os.environ.get("PGPORT") or os.environ.get("DB_PORT") or "5432"

    if not all((host, database, username, password)):
        raise RuntimeError(
            "Set DATABASE_URL, or provide PGHOST/PGDATABASE/PGUSER/PGPASSWORD "
            "(the DB_HOST/DB_NAME/DB_USER/DB_PASSWORD names also work)."
        )

    from sqlalchemy.engine import URL

    local_hosts = {"localhost", "127.0.0.1", "::1"}
    url = URL.create(
        "postgresql+psycopg",
        username=username,
        password=password,
        host=host,
        port=int(port),
        database=database,
        query={"sslmode": "disable" if host.casefold() in local_hosts else "require"},
    )
    os.environ["DATABASE_URL"] = url.render_as_string(hide_password=False)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Import JSON listings using FairRent validation and normalization."
    )
    parser.add_argument("json_file", help="Path to a JSON object or list of listings")
    parser.add_argument("--source-name", default="list.am")
    args = parser.parse_args()

    json_file = Path(args.json_file).expanduser().resolve()
    if not json_file.is_file():
        parser.error(f"JSON file not found: {json_file}")

    configure_database_url()

    from data_pipeline.cli import cli

    cli.main(
        args=[
            "import-file",
            str(json_file),
            "--source-name",
            args.source_name,
        ],
        standalone_mode=True,
    )


if __name__ == "__main__":
    main()
