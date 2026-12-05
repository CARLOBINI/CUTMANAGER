from pathlib import Path
import sys

from PySide6.QtWidgets import QApplication

from cutmanager.layout import Settings, impose
from cutmanager.licensing import LicenseProvider
from cutmanager.output import export, inspect
from cutmanager.window import main


def cli_export(argv):
    if len(argv) < 2:
        return 2
    destination, *sources = argv
    try:
        LicenseProvider().verify()
        settings = Settings()
        assets = [asset for source in sources for asset in inspect(source)]
        export(Path(destination), impose(assets, settings), settings)
    except Exception as exc:
        if sys.stderr is not None:
            print(f"CutManager: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--export":
        app = QApplication(sys.argv[:1])
        sys.exit(cli_export(sys.argv[2:]))
    main()
