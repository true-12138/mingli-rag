# -*- coding: utf-8 -*-
"""对话式测算接口：一次 step 推进一轮，图片识别单独一个上传口。

为什么不做流式：这条链路里模型只写一段结构化 JSON，前端要等 `basis`
和引用一起到齐才能排版；分块吐反而会让「先大白话、后出处」的层次闪一下。
等以后解读改成逐节生成，再换 SSE。

隐私：图片只在 `vision.analyze` 的内存里解码、识别一次，不落盘、不进日志；
响应只回特征词和置信度。
"""
from __future__ import annotations

import logging
from pathlib import Path
import sys
from typing import Any

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, UploadFile
from pydantic import BaseModel, Field

sys.path.insert(0, str(Path(__file__).resolve().parent))

import points
import reading_flow
import vision
from db import repo
from db.base import get_session
from guards import _quota, _require_token, _slot
from sqlalchemy.orm import Session

logger = logging.getLogger("mingli.api.reading")

router = APIRouter(
    prefix="/v1",
    tags=["reading"],
    dependencies=[Depends(_require_token)],
)


class HistoryTurn(BaseModel):
    role: str = Field(default="user", max_length=16)
    content: str = Field(default="", max_length=2000)


class StepRequest(BaseModel):
    message: str = Field(default="", max_length=1000)
    intent: str | None = Field(default=None, max_length=16)
    system: str | None = Field(default=None, max_length=16)
    relation: str | None = Field(default=None, max_length=16)
    slots: dict[str, Any] = Field(default_factory=dict)
    person: str | None = Field(default=None, max_length=2)
    # 视觉接口返回的特征卡，原样带回；服务端只接受词表内的词。
    vision: dict[str, Any] | None = None
    question: str | None = Field(default=None, max_length=500)
    # 最近几轮对话由前端带上来：服务端仍然无状态，但模型能看懂「那明天呢」
    # 「这个工作适合我吗」这类追问。
    history: list[HistoryTurn] = Field(default_factory=list, max_length=12)


def _birth_memory(system: str, slot: dict) -> tuple[str, str]:
    """把本次填的出生资料压成一条长期记忆；没有可记的就返回空。"""
    if not isinstance(slot, dict):
        return "", ""
    if system == "name":
        full = str(slot.get("full") or "").strip()
        if full:
            return "name", "我叫" + full
        return "", ""
    if not (slot.get("year") and slot.get("month") and slot.get("day")):
        return "", ""
    text = "我的出生时间：{} 年 {} 月 {} 日".format(
        int(slot["year"]), int(slot["month"]), int(slot["day"]),
    )
    if slot.get("hour_known"):
        text += " {:02d}:{:02d}".format(
            int(slot.get("hour") or 0), int(slot.get("minute") or 0),
        )
    elif slot.get("hour_known") is False:
        text += "（时辰不确定）"
    if slot.get("gender"):
        text += "，" + ("男" if slot["gender"] == "male" else "女")
    if slot.get("city"):
        text += "，出生在{}".format(slot["city"])
    return "birth_time", text


def _remember(session: Session, user, req: StepRequest, result: dict) -> None:
    """落两样东西：看过的盘 + 用户亲口给的出生资料。

    落库失败只记日志，不影响这次回答。
    """
    if result.get("status") != "ready":
        return
    try:
        params = result.get("chart_params") or {}
        kind = str(result.get("chart_kind") or "")
        # 每日运势借用落库的八字参数，但那张盘的摘要写的是「今日运势 · 日期」。
        # 把它也存成盘，档案里最新一张就会显示成运势摘要，模型便说「四柱没填全」。
        if params and kind and result.get("intent") != "daily":
            repo.save_chart_record(
                session, user, None, kind, params,
                result.get("chart_digest") or "", commit=False,
            )
        slots = result.get("slots") or {}
        slot = slots.get("a") if isinstance(slots.get("a"), dict) else {}
        if req.intent not in ("face", "palm") and slot:
            key, value = _birth_memory(
                req.system or str(result.get("system") or ""), slot,
            )
            if key and value:
                repo.upsert_memory(
                    session, user.id, "fact", key, value,
                    confidence=0.9, commit=False,
                )
        session.commit()
    except Exception:  # noqa: BLE001 - 落库失败不影响本次回答
        session.rollback()
        logger.warning("reading 记录档案失败", exc_info=True)


@router.post("/reading/step")
def reading_step(
    req: StepRequest,
    x_deepseek_key: str | None = Header(default=None),
    x_anonymous_id: str | None = Header(default=None, alias="X-Anonymous-Id"),
    session: Session = Depends(get_session),
    _: None = Depends(_quota),
    __: None = Depends(_slot),
) -> dict[str, Any]:
    """推进一轮对话式测算。

    槽位仍然由前端带回；`X-Anonymous-Id` 只用来取同一浏览器的长期记忆与
    看过的盘。读不到档案就按无记忆继续，不阻塞测算。
    """
    key = (x_deepseek_key or "").strip() or None
    anonymous_id = (x_anonymous_id or "").strip()[:64]
    user = None
    memories: list[Any] = []
    chart_records: list[Any] = []
    if anonymous_id:
        try:
            user = repo.get_or_create_user(session, anonymous_id)
            memories = repo.list_memories(session, user.id)
            chart_records = repo.list_chart_records(session, user.id)
        except Exception:  # noqa: BLE001 - 表缺失/库未建好都按无记忆继续
            session.rollback()
            logger.warning("reading 读取用户档案失败，按无记忆继续", exc_info=True)
            user = None
    history = [
        {"role": turn.role, "content": turn.content}
        for turn in req.history
        if turn.content.strip()
    ]
    try:
        result = reading_flow.step(
            message=req.message,
            intent=req.intent,
            system=req.system,
            relation=req.relation,
            slots=req.slots,
            person=req.person,
            vision_payload=req.vision,
            question=req.question,
            api_key=key,
            memories=memories,
            history=history,
            chart_records=chart_records,
        )
    except Exception:
        logger.exception("reading step failed intent=%s system=%s", req.intent, req.system)
        raise HTTPException(status_code=500, detail="测算失败，请稍后再试") from None
    if result.get("status") == "ready":
        # 只有真的生成了解读才扣点；need_intent / need_image / need_input / error 不扣。
        points.charge(
            session, anonymous_id or None, key, reason="reading",
            ref=str(result.get("intent") or ""),
        )
    if user is not None:
        _remember(session, user, req, result)
    if result.get("status") == "ready":
        logger.info(
            "reading ready intent=%s system=%s cited=%d",
            result.get("intent"), result.get("system"),
            len(result.get("citations_chunk_ids") or []),
        )
    return result


@router.post("/vision/analyze")
async def vision_analyze(
    file: UploadFile = File(...),
    subject: str = Form("face"),
) -> dict[str, Any]:
    """识别人脸 / 手掌，返回可核对的特征卡。

    只做几何特征提取，不输出吉凶；吉凶和解释交给 `/reading/step` 结合古籍完成。
    """
    subject = str(subject or "face").strip().lower()
    if subject not in ("face", "palm"):
        raise HTTPException(status_code=400, detail="subject 只能是 face 或 palm")
    content_type = (file.content_type or "").lower()
    if content_type and not content_type.startswith("image/"):
        raise HTTPException(status_code=400, detail="请上传图片文件（JPG / PNG）")
    data = await file.read()
    try:
        return vision.analyze(data, subject)
    except vision.VisionError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - 模型缺失等都给可读提示
        logger.exception("vision analyze failed subject=%s", subject)
        raise HTTPException(
            status_code=500,
            detail="识别服务暂时不可用，请稍后再试。",
        ) from exc
