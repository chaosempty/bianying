from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from app.routers.auth import CurrentUser
from app.services.long_memory import PreferenceKey, long_memory

router = APIRouter(prefix="/me/preferences", tags=["长期记忆"])

class PreferenceInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    value: str = Field(min_length=1, max_length=40)

@router.get("")
def list_preferences(user_id: CurrentUser):
    return long_memory.get_preferences(user_id)


@router.put("/{key}")
def update_preference(key: PreferenceKey, data: PreferenceInput, user_id: CurrentUser):
    try:
        long_memory.set_preference(user_id, key, data.value)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return {"key": key, "value": data.value}


@router.delete("/{key}")
def forget_preference(key: PreferenceKey, user_id: CurrentUser):
    if not long_memory.delete_preference(user_id, key):
        raise HTTPException(status_code=404, detail="未保存该偏好")
    return {"deleted": key}