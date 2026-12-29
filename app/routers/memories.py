from contextlib import contextmanager

from fastapi import APIRouter, HTTPException
from openai import OpenAIError, RateLimitError
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from app.routers.auth import CurrentUser
from app.services import proactive_memory
from app.services.llm import ModelChoice, configured_model, get_model_config
from app.services.long_memory import ProfileKey, long_memory
from app.services.memory_items import Kind, MemoryConflict
from app.services.memory_extractor import Extraction, FieldValue, extract

router = APIRouter(prefix="/me/memories", tags=["用户画像"])


class PreviewInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    text: str = Field(min_length=1, max_length=300)
    model: ModelChoice = Field(default_factory=configured_model)


class ConfirmInput(FieldValue):
    confirmed: StrictBool


class AddInput(ConfirmInput):
    field: Kind


class EditInput(ConfirmInput):
    version: int = Field(gt=0, strict=True)


class DeleteInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirmed: StrictBool
    version: int = Field(gt=0, strict=True)


@contextmanager
def memory_change(confirmed: bool = True):
    if not confirmed:
        raise HTTPException(422, "需要明确确认")
    try:
        yield
    except MemoryConflict as exc:
        raise HTTPException(409, str(exc)) from None


class ModeInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: proactive_memory.Mode


class DecisionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    accept: StrictBool


@router.post("/preview")
def preview(data: PreviewInput, user_id: CurrentUser) -> Extraction:
    if not get_model_config(data.model)["api_key"].strip():
        raise HTTPException(503, "所选模型未配置密钥，可以手动填写")
    try:
        return extract(data.text, data.model)
    except RateLimitError:
        raise HTTPException(429, "请求过于频繁，请稍后重试") from None
    except (ValueError, KeyError, OpenAIError):
        raise HTTPException(502, "提取失败，没有保存。请重试或手动填写") from None


@router.get("")
def read_profile(user_id: CurrentUser):
    return long_memory.profile(user_id)


@router.get("/proactive")
def read_proactive(user_id: CurrentUser):
    return proactive_memory.snapshot(user_id)


@router.put("/proactive")
def change_proactive(data: ModeInput, user_id: CurrentUser):
    proactive_memory.set_mode(user_id, data.mode)
    return proactive_memory.snapshot(user_id)


@router.post("/suggestions/{suggestion_id}")
def decide(suggestion_id: int, data: DecisionInput, user_id: CurrentUser):
    with memory_change():
        if not proactive_memory.decide(user_id, suggestion_id, data.accept):
            raise HTTPException(404, "这条建议已失效，请刷新记忆")
    return proactive_memory.snapshot(user_id)


@router.get("/items")
def list_items(user_id: CurrentUser):
    return long_memory.list_items(user_id)


@router.post("/items", status_code=201)
def add_item(data: AddInput, user_id: CurrentUser):
    with memory_change(data.confirmed):
        long_memory.add_item(user_id, data.field, data.value)
    return proactive_memory.snapshot(user_id)


@router.put("/items/{memory_id}")
def edit_item(memory_id: int, data: EditInput, user_id: CurrentUser):
    with memory_change(data.confirmed):
        if not long_memory.edit_item(user_id, memory_id, data.version, data.value):
            raise HTTPException(404, "记忆不存在")
    return proactive_memory.snapshot(user_id)


@router.delete("/items/{memory_id}")
def delete_item(memory_id: int, data: DeleteInput, user_id: CurrentUser):
    with memory_change(data.confirmed):
        if not long_memory.forget_item(user_id, memory_id, data.version):
            raise HTTPException(404, "记忆不存在")
    return proactive_memory.snapshot(user_id)


@router.put("/{field}")
def confirm(field: ProfileKey, data: ConfirmInput, user_id: CurrentUser):
    with memory_change(data.confirmed):
        long_memory.save_field(user_id, field, data.value)
    return {"field": field, "value": data.value}


@router.delete("/{field}")
def forget(field: ProfileKey, user_id: CurrentUser):
    with memory_change():
        if not long_memory.forget_field(user_id, field):
            raise HTTPException(404, "没有保存该项")
    return {"deleted": field}
