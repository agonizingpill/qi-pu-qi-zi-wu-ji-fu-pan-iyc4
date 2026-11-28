from typing import Annotated

from pydantic import BaseModel, ConfigDict, FiniteFloat, StringConstraints

class AttachPly(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
    game: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
    number: int
    clock_reading: FiniteFloat | None = None
    capture_claim: int
    repeat_move: bool


class CorrectClock(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
    clock_reading: FiniteFloat


class VerifyReplay(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ply: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
    actual: int
