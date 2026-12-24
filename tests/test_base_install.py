"""The archive imports the package without the `live` extra."""

import subprocess
import sys

LIVE_ONLY = ("redis", "psycopg2", "sqlalchemy", "sqlmodel", "gtfs_zone_db_models")


def test_everything_but_the_worker_imports_without_the_live_extra():
    code = f"""
import sys
for name in {LIVE_ONLY!r}:
    sys.modules[name] = None
import importlib, pkgutil
import gtfs_zone_rt_delay_estimator as package
for m in pkgutil.walk_packages(package.__path__, package.__name__ + "."):
    if m.name != package.__name__ + ".main":
        importlib.import_module(m.name)
"""
    subprocess.run([sys.executable, "-c", code], check=True)
