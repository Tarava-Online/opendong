"""The engines of the party games by name."""

from app.games.engine import Engine
from app.games.engines.chance import Chance
from app.games.engines.esm_famil import EsmFamil
from app.games.engines.pantomime import Pantomime
from app.games.engines.truth_dare import TruthDare

ENGINES: dict[str, Engine] = {e.game: e for e in (Pantomime(), TruthDare(), EsmFamil(), Chance())}
