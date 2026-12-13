"""Allow ``python -m home_media_hub``."""

import sys

from home_media_hub.cli import main

if __name__ == "__main__":
    sys.exit(main())
