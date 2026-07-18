"""Frozen entry point that can verify packaged services before GUI imports."""

import json
import sys
from pathlib import Path


def main():
    if "--packaged-service-self-test" in sys.argv:
        index = sys.argv.index("--packaged-service-self-test")
        output_path = sys.argv[index + 1] if len(sys.argv) > index + 1 else ""
        if output_path and getattr(sys, "frozen", False):
            from google_ads_runtime import service_availability
            Path(output_path).write_text(
                json.dumps(service_availability(), indent=2), encoding="utf-8"
            )
            return

    from modern_gui import main as gui_main
    gui_main()


if __name__ == "__main__":
    main()
