from io import StringIO
from pathlib import Path
from types import SimpleNamespace

from alembic import command
from alembic.config import Config

from app import config as application_config


def test_mysql_upgrade_accepts_percent_encoded_credentials_and_socket(monkeypatch):
    backend = Path(__file__).resolve().parents[1]
    output = StringIO()
    migration = Config(str(backend / "alembic.ini"), output_buffer=output)
    migration.set_main_option("script_location", str(backend / "alembic"))
    url = "mysql+asyncmy://test:p%40ss%25word@localhost/test?unix_socket=%2Frun%2Fmysqld%2Fmysql.sock"
    monkeypatch.setattr(application_config, "get_settings", lambda: SimpleNamespace(database_url=url))

    command.upgrade(migration, "0008_automated_withdrawals:head", sql=True)

    assert migration.get_main_option("sqlalchemy.url") == url
    sql = output.getvalue()
    assert "ALTER TABLE wallets ADD COLUMN bonus_balance_micros" in sql
    assert "ALTER TABLE ledger_entries ADD COLUMN bonus_amount_micros" in sql
    assert "ALTER TABLE participants ADD COLUMN bonus_bounty_micros" in sql
    assert "ALTER TABLE kills ADD COLUMN bonus_bounty_micros" in sql
    assert "ALTER TABLE rounds ADD COLUMN cash_star_rewards" in sql
