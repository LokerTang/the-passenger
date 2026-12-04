import json
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

FIXTURES = Path(__file__).parent / "fixtures"


def load_sample() -> dict:
    return json.loads((FIXTURES / "left_ticket_sample.json").read_text(encoding="utf-8"))
