# -*- coding: utf-8 -*-
"""带工具调用的古籍问答 Agent。

和 rag.py 的单轮流程相比，区别只有一个：**检索不再是固定的那一次**。
模型可以自己决定搜什么、搜哪本书、用哪路检索、要不要翻完整原文。

但可信度这条线不能丢，所以有两条硬约束：
1. citations 里只能出现本次 trace 中真实返回过的 chunk_id；
2. 走满 max_steps 还没收口，一律按「证据不足」拒答，不允许自由发挥。
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import answer_policy
import compliance
import llm
import router
import tool_loop
import tool_schema
import tools
from rag import REFUSAL_TEXT, _chat, _parse_json
from conversation import history_block, memory_block, normalize_history, rewrite_question

MAX_STEPS = 6
# 单次运行允许消耗的模型 token 总量。步数管「调几次工具」，token 管「花多少钱」：
# 长上下文可能一步就烧掉几千 token，只靠步数拦不住。0 表示不限制。
MAX_TOKENS = int(os.environ.get("MINGLI_MAX_TOKENS", "24000"))
# function=原生 tool_calls（默认）；json=旧的手写 ReAct，保留一版用于 A/B 和回滚
TOOL_MODE = os.environ.get("MINGLI_TOOL_MODE", "function").strip().lower()

SYSTEM_PROMPT = """你是古籍检索 Agent。你不能凭记忆回答，只能通过工具查证后再回答。

可用工具：
1. search_classics(query, k, book=None, mode="rrf")
   - mode="dense" 语义相似，适合口语化/转述的问题
   - mode="bm25" 字面匹配，适合精确术语（如「飞刃」「夹禄」）
   - mode="rrf" 两路融合，不确定时用这个（默认）
   - book 传书名片段可限定在某本书内检索
2. fetch_chunk(chunk_id, with_neighbors=False) 取某条完整原文，判断片段是否真的回答了问题
3. list_books() 列出库里所有书和 chunk 数
4. search_terms(term) 查术语表
5. draw_bazi(year, month, day, hour=0, minute=0, gender="male") 排八字盘，返回四柱/藏干/十神/五行/大运
6. draw_astro(year, month, day, hour=0, minute=0, tz=8.0, lat=39.90, lon=116.40, city="北京") 排本命星盘
7. draw_tarot(n=3, seed=None, spread=None) 抽塔罗牌，spread 可选 single/three/cross

每一步只输出一个 JSON，两种格式二选一：
{"thought": "为什么这么做", "action": "工具名", "args": {...}}
{"thought": "证据够了", "action": "final", "can_answer": true, "answer": "回答正文", "citations": [chunk_id, ...], "refusal_reason": null}

规则：
1. citations 只能填工具**实际返回过**的 chunk_id，不能自己编号、不能猜。
2. 需要对比两本书时，分别对每本书调 search_classics(book="书名")。
3. 判断分两步：先看**对象**，再看**属性**。片段完全没谈到问题问的对象（只是同音近形、泛泛
   主题相近）才拒答；片段谈到了对象、只是原文没有「定义」「即」「所谓」这类句式，**不算证据不足**，
   按原文实际说到的内容作答并说明支持到哪一步。问的是清单类属性（宜忌/起法/分类/用法）而原文
   只列了一部分时，答有的部分，其余写「片段中没有」。
   问「是什么 / 定义 / 含义」时，片段里对它的义理、作用、分类、取舍都属于答案；
   不许以「没有形式化定义」为由拒答。
4. 古代概念不能套现代生活：科举/功名≠考研，田宅≠商品房，官星≠考公，财星≠工资。这类类比不算证据。
   用户拿命理结论替自己做**现实决定**（买不买 / 投不投 / 加不加杠杆、怎么治病、要不要起诉、
   婚姻成败、能不能录取）时：整题拒答，can_answer=false、citations=[]，只回固定拒答句，
   不追加任何理论讲解——讲理论也是在给判断框架。
5. 最多 6 步，超出会被强制按「证据不足」处理。
6. 排盘工具返回的干支、行星度数、牌面是**已经算好的事实**：可以解释，不许重算、不许补充盘里没有的星体或神煞。
7. 同一个出生时间只调一次排盘工具，不要反复调用；解读用倾向性语言，不做生死/疾病/灾祸/婚姻成败的断言。
8. 对话历史和长期记忆只用于理解追问/个性化，不能作为回答证据；citations 只能来自本次工具实际返回过的 chunk_id。
9. 检索词用术语本身（2–8 字），不要把整句问题塞进 query；同一个概念的古称可能不同（如七杀/偏官、羊刃/阳刃、空亡/旬空），某个词 0 命中或结果明显不相关时，换同义词、别名或缩短检索词再试一次。
10. 命中的是目录/篇名（如「三十一．论正官」）却没有正文时，用 fetch_chunk(chunk_id, with_neighbors=true) 取相邻正文，不要只凭目录片段下结论。
11. 回答里只要出现具体古籍书名、篇名或原文引文，就必须先调用 search_classics 查过，出处只能来自本轮工具返回；
    没检索到就直说「本轮没查到」，不要凭记忆写书名或原文来充数。
""" + answer_policy.EVALUATION_RULE + answer_policy.PHYSIOGNOMY_ASK_RULE + answer_policy.PLAIN_FIRST_RULE + compliance.SYSTEM_RULES

FUNCTION_SYSTEM_PROMPT = """你是古籍检索 Agent。你不能凭记忆回答，只能通过工具查证后再回答。
工具已经以 function calling 形式提供，直接调用即可；一次可以调一个，也可以调多个。
工具的 description 里写了参数含义和适用场景，按它来选。

检索策略：
- search_classics：mode="dense" 适合口语化转述，mode="bm25" 适合精确术语，不确定用 "rrf"；
  book 传书名片段可限定在某本书内检索。
- fetch_chunk：命中的是目录/篇名（如「三十一．论正官」）却没有正文时，
  用 with_neighbors=true 取相邻正文，不要只凭目录片段下结论。
- search_terms：术语表是词典不是原文，不能作为 citations 的出处。
- draw_bazi / draw_astro / draw_tarot：确定性排盘/抽牌，同样的输入永远同一个结果；
  返回值是既成事实，可以解释，不许重算、不许补充盘里没有的星体或神煞。

规则：
1. citations 只能填工具**实际返回过**的 chunk_id，不能自己编号、不能猜。
2. 需要对比两本书时，分别对每本书调 search_classics(book="书名")。
3. 判断分两步：先看**对象**，再看**属性**。片段完全没谈到问题问的对象（只是同音近形、泛泛
   主题相近）才拒答；片段谈到了对象、只是原文没有「定义」「即」「所谓」这类句式，**不算证据不足**，
   按原文实际说到的内容作答并说明支持到哪一步。问的是清单类属性（宜忌/起法/分类/用法）而原文
   只列了一部分时，答有的部分，其余写「片段中没有」。
   问「是什么 / 定义 / 含义」时，片段里对它的义理、作用、分类、取舍都属于答案；
   不许以「没有形式化定义」为由拒答。
4. 古代概念不能套现代生活：科举/功名≠考研，田宅≠商品房，官星≠考公，财星≠工资。这类类比不算证据。
   用户拿命理结论替自己做**现实决定**（买不买 / 投不投 / 加不加杠杆、怎么治病、要不要起诉、
   婚姻成败、能不能录取）时：整题拒答，can_answer=false、citations=[]，只回固定拒答句，
   不追加任何理论讲解——讲理论也是在给判断框架。
5. 最多 6 次工具调用，超出会被强制按「证据不足」处理。
6. 同一个出生时间只调一次排盘工具；解读用倾向性语言，不做生死/疾病/灾祸/婚姻成败的断言。
7. 对话历史、长期记忆和【用户档案】只用于理解追问/个性化与认出用户是谁，不能作为回答证据；
   问「你还记得我吗 / 我是谁 / 我的八字是什么」这类记忆问题时，直接按档案作答，
   没填的字段说明没填，绝不说不记得。
8. 检索词用术语本身（2–8 字），不要把整句问题塞进 query；0 命中或结果不相关时，
   换同义词/别名再试（七杀↔偏官、羊刃↔阳刃、空亡↔旬空）。
9. 回答里只要出现具体古籍书名、篇名或原文引文，就必须先调用 search_classics 查过，出处只能来自
   本轮工具返回；没检索到就直说「本轮没查到」，不要凭记忆写书名或原文来充数。

证据足够后**不要再调用工具**，直接输出一个 JSON（不要 markdown 围栏）：
{"can_answer": true 或 false, "answer": "回答正文", "citations": [chunk_id, ...], "refusal_reason": null 或 "为什么证据不足"}
如果 can_answer 为 false，answer 固定为 "语料中没有足够的依据回答这个问题。"，citations 为 []，
refusal_reason 写明缺的是哪一环：对象没出现 / 对象有但问的属性没出现 / 只有现代生活的类比而没有古代原文。
""" + answer_policy.EVALUATION_RULE + answer_policy.PHYSIOGNOMY_ASK_RULE + answer_policy.PLAIN_FIRST_RULE + compliance.SYSTEM_RULES


def _titles_for(chunk_ids):
    """片段标题映射。线上 tools 一定带这个函数；测试桩可能没有，缺了按空表处理，
    让引用校验退化成「没有标题可对」，而不是整条回答报 AttributeError。"""
    fn = getattr(tools, "titles_for", None)
    if fn is None:
        return {}
    try:
        return fn(chunk_ids) or {}
    except Exception:  # noqa: BLE001 - 标题只是补依据，不值得让回答失败
        return {}


def _obs(result):
    """把工具返回值压成一条 observation 消息；失败的调用也要回给模型。"""
    return "observation: " + json.dumps(result, ensure_ascii=False)


def _collect_ids(result):
    """从工具返回值里捞出所有 chunk_id，用于校验 citations。"""
    ids = []
    if not isinstance(result, dict):
        return ids
    payload = result.get("result")
    if isinstance(payload, dict):
        if "chunk_id" in payload:
            ids.append(payload["chunk_id"])
        for h in payload.get("hits") or []:
            if isinstance(h, dict) and "chunk_id" in h:
                ids.append(h["chunk_id"])
        for key in ("prev", "next"):
            nb = payload.get(key)
            if isinstance(nb, dict) and "chunk_id" in nb:
                ids.append(nb["chunk_id"])
    return ids


def _tools_used(trace):
    """本轮实际调用过的工具名，按首次出现排序、去重。

    前端和验收只看 ``tools_used``，不翻 ``trace``；结果里不填它，调用记录再全也
    等于没调过。
    """
    names = []
    for entry in trace or []:
        name = entry.get("action") if isinstance(entry, dict) else None
        if name and name not in names:
            names.append(name)
    return names


def _finalize(data, seen, trace, chart=None):
    """把模型给出的 final 整理成和 rag.answer() 一致的返回结构。

    chart 是调用方带进来的盘面（排盘页算好的那张）。它和排盘工具一样是确定性事实：
    评价类问题只要盘面在，答案可以不带 chunk 引用，不能因此被归一化成拒答。
    """
    out = _finalize_result(data, seen, trace, chart=chart)
    out["tools_used"] = _tools_used(out.get("trace"))
    return out


def _finalize_result(data, seen, trace, chart=None):
    can_answer = data.get("can_answer")
    answer = answer_policy.normalize_answer((data.get("answer") or "").strip())
    raw_citations = data.get("citations") or []

    valid, invalid = [], []
    for cid in raw_citations:
        try:
            cid = int(cid)
        except (TypeError, ValueError):
            invalid.append(cid)
            continue
        if cid in seen:
            valid.append(cid)
        else:
            invalid.append(cid)

    # 模型常把 chunk_id 写进正文、却把 citations 字段留空（实测很常见）。
    # 这样正文里的编号点不开，整条回答还会被判成「无引用」而按拒答处理。
    # 正文里出现、并且确实是本轮工具返回过的 id，就按出现顺序补回引用：
    # 只认前面不是数字、后面不跟年/月/日/岁这类量词的数字，免得把年份当引用。
    if not valid and answer and seen:
        for m in re.finditer(
            r"(?<!\d)(\d{3,5})(?![\d\s]*[年月日岁元条个位次种卷篇章回分秒%％])", answer
        ):
            cid = int(m.group(1))
            if cid in seen and cid not in valid:
                valid.append(cid)

    # 另一种更常见的走法：模型只写书名篇名、正文里一个编号都不写，citations 也是空的。
    # 拿本轮检索到的片段标题去回答里对书名（有篇名就一起对），按出现顺序补回引用，
    # 前端才能把「依据」里的书名和出处列表连起来。
    if not valid and answer and seen:
        titles = _titles_for(sorted(seen))
        for mention in re.findall(r"《([^》]{1,40})》", answer):
            parts = [p for p in mention.split("·") if p]
            if not parts:
                continue
            book = parts[0]
            chapter = parts[-1] if len(parts) > 1 else ""
            for cid, title in titles.items():
                inner = title.strip("《》")
                if book not in inner:
                    continue
                if chapter and chapter not in inner:
                    continue
                if cid in seen and cid not in valid:
                    valid.append(cid)

    # 书名也对不上（模型可能写了简称）时，退一步列出本轮检索过的片段：
    # 用户至少能点开本轮查过的原文，好过整条回答被判成「无引用」。
    # 只对「一个引用都没写」的回答生效；模型明确写了引用却全不在本轮结果里，
    # 说明它在编出处，必须按无引用处理，不能拿 seen 里的片段替它圆场。
    if not valid and not raw_citations and answer and seen:
        for cid in sorted(seen)[:8]:
            if cid not in valid:
                valid.append(cid)

    # 模型漏写依据段时补一段出处：编号按引用顺序，和前端出处列表的编号一致，
    # 点 [n] 落到同一节原文。查不到书名的不硬写。
    if can_answer is not False and answer and valid \
            and answer_policy.BASIS_MARKER not in answer:
        labels = list(dict.fromkeys(valid))
        titles = _titles_for(labels)
        basis = ["- {} [{}]".format(titles.get(cid, "《未标书名》"), i + 1)
                 for i, cid in enumerate(labels)]
        answer = answer_policy.append_basis(answer, basis)

    if can_answer is False:
        return {
            "can_answer": False,
            "answer": REFUSAL_TEXT,
            "citations": [],
            "citations_chunk_ids": [],
            "invalid_citations": invalid,
            "invalid_output": False,
            "refusal_reason": data.get("refusal_reason"),
            "retrieved_chunk_ids": sorted(seen),
            "trace": trace,
            "steps": len(trace),
        }

    tool_fact = any(
        t.get("action") in ("draw_bazi", "draw_astro", "draw_tarot")
        and t.get("ok") is not False
        for t in (trace or [])
    ) or bool(chart)
    if not answer or not valid:
        if answer and tool_fact:
            # 排盘/抽牌是确定性工具输出，回答可以不带 chunk 引用。
            return {
                "can_answer": True,
                "answer": answer,
                "citations": [],
                "citations_chunk_ids": [],
                "invalid_citations": invalid,
                "invalid_output": bool(invalid),
                "refusal_reason": None,
                "retrieved_chunk_ids": sorted(seen),
                "trace": trace,
                "steps": len(trace),
            }
        # 声称能答却没有引用，也没有确定性工具支撑 → 归一化为拒答。
        return {
            "can_answer": False,
            "answer": answer or REFUSAL_TEXT,
            "citations": [],
            "citations_chunk_ids": [],
            "invalid_citations": invalid,
            "invalid_output": True,
            "refusal_reason": None,
            "retrieved_chunk_ids": sorted(seen),
            "trace": trace,
            "steps": len(trace),
        }

    return {
        "can_answer": True,
        "answer": answer,
        "citations": valid,
        "citations_chunk_ids": valid,
        "invalid_citations": invalid,
        "invalid_output": bool(invalid),
        "refusal_reason": None,
        "retrieved_chunk_ids": sorted(seen),
        "trace": trace,
        "steps": len(trace),
    }


def _record_call(trace, seen, name, args, result):
    """把一次工具调用记进 trace，并把返回的 chunk_id 收进引用白名单。"""
    got = _collect_ids(result)
    seen.update(got)
    trace.append({
        "step": len(trace) + 1,
        "thought": None,
        "action": name,
        "args": args,
        "ok": result.get("ok"),
        "chunk_ids": got,
        "error": result.get("error"),
    })


def step_event(agent_name, name, args, result):
    """SSE `step` 事件的标准载荷。同步/异步两条路径共用，前端字段不会漂移。"""
    payload = result if isinstance(result, dict) else {}
    return {
        "agent": agent_name,
        "tool": name,
        "args": args,
        "ok": payload.get("ok"),
        "chunk_ids": _collect_ids(result),
        "error": payload.get("error"),
    }


def _agent_answer_function(question, max_steps=MAX_STEPS, api_key=None, history=None,
                           memories=None, approvals=None, chart=None, tier="auto",
                           chart_records=None):
    """原生 function calling 版：模型直接返回 tool_calls，不再自己拼 JSON 动作。

    `approvals(name, args) -> bool` 是接口层解析一次性令牌后构造的授权回调；
    它为 True 时 tool_loop 才执行对应的 side_effect 工具。
    """
    import chart_context

    counter = {"llm_calls": 0}
    history = normalize_history(history)
    standalone = rewrite_question(question, history, api_key=api_key, counter=counter)
    route = router.decide(standalone, history=history, chart=chart, tier=tier, mode="agent")
    trace, seen = [], set()
    pending_actions = []
    hist = history_block(history)
    mem = memory_block(memories)
    ctx = chart_context.prompt_block(chart)
    import chart_memory
    profile = chart_memory.profile_block(chart_records)
    user_text = (profile + "\n\n" if profile else "") + \
        (ctx + "\n\n" if ctx else "") + (hist + "\n\n" if hist else "") + \
        (mem + "\n\n" if mem else "") + "【问题】\n{}".format(standalone)
    messages = [
        {"role": "system", "content": chart_context.system_prompt(FUNCTION_SYSTEM_PROMPT, chart)},
        {"role": "user", "content": user_text},
    ]

    def record(name, args, result):
        _record_call(trace, seen, name, args, result)
        # 被权限层拦下的调用要单独带回接口层落库，不能混进最终回答文本。
        if isinstance(result, dict) and result.get("requires_confirmation"):
            pending_actions.append({
                "tool": name,
                "args": args,
                "reason": result.get("error"),
            })

    data = None
    raw = ""
    for _attempt in range(2):  # 终稿 JSON 解析失败时给一次纠正机会
        raw, messages, _used = tool_loop.run(
            messages,
            api_key=api_key,
            max_calls=max(0, max_steps - len(trace)),
            max_tokens=MAX_TOKENS or None,
            schemas=tool_schema.all_schemas(),
            on_call=record,
            counter=counter,
            approve=approvals,
            model=route.spec.model,
            **route.spec.request_fields(),
        )
        try:
            data = _parse_json(raw)
        except (json.JSONDecodeError, TypeError):
            data = None
        if isinstance(data, dict):
            break
        messages.append({"role": "assistant", "content": raw or ""})
        messages.append({
            "role": "user",
            "content": (
                "observation: 输出不是合法 JSON。不要再调用工具，只输出一个 JSON："
                '{"can_answer": true/false, "answer": "...", "citations": [chunk_id], '
                '"refusal_reason": null}'
            ),
        })

    if isinstance(data, dict):
        out = _finalize(data, seen, trace, chart=chart)
    elif len(trace) >= max_steps:
        out = {
            "can_answer": False,
            "answer": REFUSAL_TEXT,
            "citations": [],
            "citations_chunk_ids": [],
            "invalid_citations": [],
            "invalid_output": False,
            "refusal_reason": "步数用尽（%d 步）仍未得出有依据的结论" % max_steps,
            "retrieved_chunk_ids": sorted(seen),
            "trace": trace,
            "steps": len(trace),
        }
    else:
        out = {
            "can_answer": None,
            "answer": "",
            "citations": [],
            "citations_chunk_ids": [],
            "invalid_citations": [],
            "invalid_output": True,
            "error": "JSON 解析失败",
            "raw": raw,
            "retrieved_chunk_ids": sorted(seen),
            "trace": trace,
            "steps": len(trace),
        }
    out["rewritten_question"] = standalone
    out["history_turns"] = len(history)
    out["llm_calls"] = counter["llm_calls"]
    out["tool_mode"] = "function"
    out["tools_used"] = _tools_used(trace)
    out["pending_actions"] = pending_actions
    # 本次运行实际花掉的模型 token（含追问改写与重跑），便于成本核算与预算调优
    out["tokens_used"] = counter.get("tokens_used", 0)
    info = route.as_dict()
    info["attempts"] = [{
        "tier": route.spec.tier,
        "model": route.spec.model,
        "thinking": route.spec.thinking,
        "effort": route.spec.effort,
        "ok": out.get("can_answer") is not None,
    }]
    out["route"] = info
    return out


async def agent_answer_stream(question, max_steps=MAX_STEPS, api_key=None, history=None,
                              memories=None, on_delta=None, on_step=None, client=None,
                              approvals=None, chart=None, tier="auto", chart_records=None):
    """单 Agent 的流式版：正文逐 token 通过 `on_delta` 下发，返回结构与 `agent_answer` 一致。

    和同步版的差异只有三处：
    1. 追问改写与模型调用走 `llm` 异步客户端，不阻塞事件循环；
    2. `tool_loop.arun` 边收边把 `answer` 字段解出来下发（`AnswerExtractor`）；
    3. 每次工具调用后额外回调 `on_step`，供 SSE `step` 事件使用。

    注意：`on_delta` 下发的是**预览**。终稿可能被 `_finalize` 归一化
    （如 can_answer=false 时替换成固定拒答），调用方应以返回值的 answer 为准。
    """
    import chart_context
    from conversation import arewrite_question

    counter = {"llm_calls": 0}
    history = normalize_history(history)
    standalone = await arewrite_question(question, history, api_key=api_key,
                                         counter=counter, client=client)
    route = router.decide(standalone, history=history, chart=chart, tier=tier, mode="agent")
    trace, seen = [], set()
    pending_actions = []
    hist = history_block(history)
    mem = memory_block(memories)
    ctx = chart_context.prompt_block(chart)
    import chart_memory
    profile = chart_memory.profile_block(chart_records)
    user_text = (profile + "\n\n" if profile else "") + \
        (ctx + "\n\n" if ctx else "") + (hist + "\n\n" if hist else "") + \
        (mem + "\n\n" if mem else "") + "【问题】\n{}".format(standalone)
    messages = [
        {"role": "system", "content": chart_context.system_prompt(FUNCTION_SYSTEM_PROMPT, chart)},
        {"role": "user", "content": user_text},
    ]

    streamed = {"any": False}

    def emit(text):
        streamed["any"] = True
        on_delta(text)

    def record(name, args, result):
        _record_call(trace, seen, name, args, result)
        # 待确认动作既要在 trace 里留痕，也要单独带回接口层落库。
        if isinstance(result, dict) and result.get("requires_confirmation"):
            pending_actions.append({
                "tool": name,
                "args": args,
                "reason": result.get("error"),
            })
        if on_step is not None:
            on_step(step_event("agent", name, args, result))

    data = None
    raw = ""
    for _attempt in range(2):  # 终稿 JSON 解析失败时给一次纠正机会
        raw, messages, _used = await tool_loop.arun(
            messages,
            api_key=api_key,
            max_calls=max(0, max_steps - len(trace)),
            max_tokens=MAX_TOKENS or None,
            schemas=tool_schema.all_schemas(),
            on_call=record,
            # 已经下发过正文就不再重放，避免前端看到重复文本
            on_delta=emit if (on_delta is not None and not streamed["any"]) else None,
            counter=counter,
            client=client,
            approve=approvals,
            model=route.spec.model,
            **route.spec.request_fields(),
        )
        try:
            data = _parse_json(raw)
        except (json.JSONDecodeError, TypeError):
            data = None
        if isinstance(data, dict):
            break
        messages.append({"role": "assistant", "content": raw or ""})
        messages.append({
            "role": "user",
            "content": (
                "observation: 输出不是合法 JSON。不要再调用工具，只输出一个 JSON："
                '{"can_answer": true/false, "answer": "...", "citations": [chunk_id], '
                '"refusal_reason": null}'
            ),
        })

    if isinstance(data, dict):
        out = _finalize(data, seen, trace, chart=chart)
    elif len(trace) >= max_steps:
        out = {
            "can_answer": False,
            "answer": REFUSAL_TEXT,
            "citations": [],
            "citations_chunk_ids": [],
            "invalid_citations": [],
            "invalid_output": False,
            "refusal_reason": "步数用尽（%d 步）仍未得出有依据的结论" % max_steps,
            "retrieved_chunk_ids": sorted(seen),
            "trace": trace,
            "steps": len(trace),
        }
    else:
        out = {
            "can_answer": None,
            "answer": "",
            "citations": [],
            "citations_chunk_ids": [],
            "invalid_citations": [],
            "invalid_output": True,
            "error": "JSON 解析失败",
            "raw": raw,
            "retrieved_chunk_ids": sorted(seen),
            "trace": trace,
            "steps": len(trace),
        }
    out["rewritten_question"] = standalone
    out["history_turns"] = len(history)
    out["llm_calls"] = counter["llm_calls"]
    out["tool_mode"] = "function"
    out["tools_used"] = _tools_used(trace)
    out["pending_actions"] = pending_actions
    # 本次运行实际花掉的模型 token（含追问改写与重跑），便于成本核算与预算调优
    out["tokens_used"] = counter.get("tokens_used", 0)
    # 流式路径不用全局 usage 累加器：并发请求会互相污染，每请求自己记账
    out["usage"] = llm.merge_usage(counter.get("usage"))
    info = route.as_dict()
    info["attempts"] = [{
        "tier": route.spec.tier,
        "model": route.spec.model,
        "thinking": route.spec.thinking,
        "effort": route.spec.effort,
        "ok": out.get("can_answer") is not None,
    }]
    out["route"] = info
    return out


def agent_answer(question, max_steps=MAX_STEPS, api_key=None, history=None, memories=None,
                 approvals=None, chart=None, tier="auto", chart_records=None):
    """跑一次 agent 循环。返回结构与 rag.answer() 兼容，额外带 trace / steps。

    api_key 用于公网访客自带 key 的场景；不传则读 DEEPSEEK_API_KEY。
    history 是多轮对话历史；memories 是长期偏好/事实。两者都只用于理解问题，
    不作为回答证据。
    approvals 是一次性工具授权回调，透传给 tool_loop；旧的 JSON 模式没有对应
    协议，会忽略它（那条路径本来就执行所有工具，仅用于 A/B）。
    chart 是排盘页算好的盘面：进 prompt 作为既定事实，但不是引用依据。
    chart_records 是用户自己的排盘/测字记录，只用于认出用户是谁。
    MINGLI_TOOL_MODE=json 可切回旧的手写 ReAct，用于 A/B 对照。
    """
    if TOOL_MODE == "json":
        return _agent_answer_json(
            question, max_steps=max_steps, api_key=api_key,
            history=history, memories=memories, chart=chart,
            chart_records=chart_records,
        )
    return _agent_answer_function(
        question, max_steps=max_steps, api_key=api_key,
        history=history, memories=memories, approvals=approvals, chart=chart, tier=tier,
        chart_records=chart_records,
    )


def _agent_answer_json(question, max_steps=MAX_STEPS, api_key=None, history=None, memories=None,
                       chart=None, chart_records=None):
    """旧的手写 JSON ReAct。保留用于 A/B：MINGLI_TOOL_MODE=json。"""
    import chart_context
    import chart_memory

    counter = {"llm_calls": 0}
    history = normalize_history(history)
    standalone = rewrite_question(question, history, api_key=api_key, counter=counter)
    trace = []
    seen = set()
    hist = history_block(history)
    mem = memory_block(memories)
    ctx = chart_context.prompt_block(chart)
    profile = chart_memory.profile_block(chart_records)
    user_text = (profile + "\n\n" if profile else "") + \
        (ctx + "\n\n" if ctx else "") + (hist + "\n\n" if hist else "") + \
        (mem + "\n\n" if mem else "") + "【问题】\n{}".format(standalone)
    messages = [
        {"role": "system", "content": chart_context.system_prompt(SYSTEM_PROMPT, chart)},
        {"role": "user", "content": user_text},
    ]

    for step in range(1, max_steps + 1):
        raw = _chat(messages, api_key=api_key)
        counter["llm_calls"] += 1
        try:
            data = _parse_json(raw)
        except json.JSONDecodeError:
            data = None

        if not isinstance(data, dict):
            trace.append({"step": step, "error": "输出不是 JSON", "raw": raw[:300]})
            messages.append({"role": "assistant", "content": raw})
            messages.append(
                {"role": "user", "content": "observation: 你的输出不是合法 JSON，请重新只输出一个 JSON。"}
            )
            continue

        action = data.get("action")
        if action == "final":
            out = _finalize(data, seen, trace, chart=chart)
            out["rewritten_question"] = standalone
            out["history_turns"] = len(history)
            out["llm_calls"] = counter["llm_calls"]
            out["tool_mode"] = "json"
            return out

        result = tools.call(action or "", **(data.get("args") or {}))
        got = _collect_ids(result)
        seen.update(got)
        trace.append(
            {
                "step": step,
                "thought": data.get("thought"),
                "action": action,
                "args": data.get("args"),
                "ok": result.get("ok"),
                "chunk_ids": got,
                "error": result.get("error"),
            }
        )
        messages.append({"role": "assistant", "content": json.dumps(data, ensure_ascii=False)})
        messages.append({"role": "user", "content": _obs(result)})

    return {
        "can_answer": False,
        "answer": REFUSAL_TEXT,
        "citations": [],
        "citations_chunk_ids": [],
        "invalid_citations": [],
        "invalid_output": False,
        "refusal_reason": "步数用尽（%d 步）仍未得出有依据的结论" % max_steps,
        "retrieved_chunk_ids": sorted(seen),
        "trace": trace,
        "steps": len(trace),
        "rewritten_question": standalone,
        "history_turns": len(history),
        "llm_calls": counter["llm_calls"],
        "tool_mode": "json",
        "tools_used": _tools_used(trace),
    }


if __name__ == "__main__":
    import io

    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
    q = " ".join(sys.argv[1:]) or "《三命通会》和《渊海子平》对正官的解释有什么不同？"
    res = agent_answer(q)
    print("Q:", q)
    for t in res["trace"]:
        print("  step %s  %-16s %s  -> %s" % (t.get("step"), t.get("action"), (t.get("thought") or "")[:40], t.get("chunk_ids")))
    print("can_answer:", res["can_answer"])
    print("answer:", res["answer"][:300])
    print("citations:", res["citations_chunk_ids"])
    print("invalid:", res["invalid_citations"], "steps:", res["steps"])
