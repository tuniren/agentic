#!/usr/bin/env python3
"""Run isolated PostgreSQL tests using deployment credentials without printing them."""
import argparse
import os
import sys
from deployment import ROOT, live_settings, run, settings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="root@192.168.6.162")
    parser.add_argument("--settings-file")
    args = parser.parse_args()
    values = settings(args.settings_file, base=live_settings(args.host, "agentic"))
    environment = dict(os.environ)
    environment.update({"AGENTIC_TEST_POSTGRES_ADMIN_URL": values["DB_URL"],
                        "AGENTIC_TEST_POSTGRES_USERNAME": values["DB_USERNAME"],
                        "AGENTIC_TEST_POSTGRES_PASSWORD": values["DB_PASSWORD"]})
    run([sys.executable, "-m", "pytest", "--junitxml=.tools/python-tests.xml"], cwd=ROOT, env=environment)


if __name__ == "__main__":
    main()
