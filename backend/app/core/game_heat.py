import os
from functools import cache
from typing import Annotated

from pydantic import AwareDatetime, BaseModel, Field


class GameHeat(BaseModel):
    slug: Annotated[str, Field(min_length=1, max_length=80, pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")]
    operation: Annotated[str, Field(min_length=1, max_length=160)]
    score: Annotated[int, Field(strict=True, ge=1, le=10000)]
    occurred_at: AwareDatetime


@cache
def get_heat_weights() -> dict[str, int]:
    defaults = {"play": 1, "like": 3, "favorite": 5, "comment": 4}
    weights = {
        kind: int(os.getenv(f"GAME_HEAT_{kind.upper()}_WEIGHT", default))
        for kind, default in defaults.items()
    }
    if any(not 1 <= weight <= 10000 for weight in weights.values()):
        raise ValueError("Game heat weights must be integers from 1 to 10000")
    return weights
