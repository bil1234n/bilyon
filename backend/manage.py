#!/usr/bin/env python
import os
import sys

from config.which import settings_module

if __name__ == "__main__":
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", settings_module())
    if os.environ.get("DATABASE_URL_UNPOOLED"):
        # Neon's pooled address hands every transaction to another connection, which is right for the website. Commands
        # such as migrate need one connection from start to finish, so they use the direct address.
        os.environ["DATABASE_URL"] = os.environ["DATABASE_URL_UNPOOLED"]
    from django.core.management import execute_from_command_line

    execute_from_command_line(sys.argv)
