"""Copy an explicit source allowlist into a new local directory. No deployment."""
from pathlib import Path
import shutil
import sys

HERE = Path(__file__).resolve().parent
MODULES = {
    '': 'forecast_cloud forecast_journal goal_markets league_data prematch_archive',
    'goal_radar': ('__init__ adapters cadence collector core evaluation model '
                   'neon_offline poisson sources storage trial'),
    'odds_radar': '__init__ budget cloud core trial watch',
}


def stage(target):
    target.mkdir()
    for name in ('main.py', 'pyproject.toml', 'uv.lock'):
        shutil.copyfile(HERE / name, target / name)
    for package, names in MODULES.items():
        (target / package).mkdir(exist_ok=True)
        for name in names.split():
            path = Path(package) / (name + '.py')
            shutil.copyfile(HERE.parent / path, target / path)


if __name__ == '__main__':
    stage(Path(sys.argv[1]))
