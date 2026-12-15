from pydantic import BaseModel, ConfigDict


class Contract(BaseModel):
    """Base dos contratos: rejeita campos desconhecidos em vez de ignorá-los."""

    model_config = ConfigDict(extra="forbid")
