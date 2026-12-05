# -*- coding: utf-8 -*-
"""问句意图：先认「用户到底在要什么」，再决定走哪条回答路径。

为什么规则优先
--------------
上一层的 ``router.py`` 已经证明：30 道题养不出分类器，规则 + 可读信号更稳。
意图识别同理——问候、问系统、求释义、追问、深问、敏感建议这几类问法在
中文里有稳定的句式特征，规则就能覆盖大部分；剩下的长尾再交给小模型。

小模型默认关闭
--------------
``MINGLI_INTENT_LLM`` 默认 off：意图分类每轮都跑，调模型会把「省下来的钱」
又花回去。规则置信度低于 ``PARSER_FLOOR`` 时才调用解析器；解析器失败就
退回规则结果，不阻塞回答。解析器复用 ``rag._chat``，不新增密钥。

意图只描述「问的是什么」，不决定「用哪个模型」——那是 ``dispatch`` 的事。
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field

GREET = "greet"
META = "meta"
SENSITIVE_ADVICE = "sensitive_advice"
CHART_READ = "chart_read"
FORTUNE_EVAL = "fortune_eval"
DAILY = "daily"
FOLLOWUP = "followup"
DEEP = "deep"
DEFINITION = "definition"
LOOKUP = "lookup"

INTENTS = (
    CHART_READ,
    FORTUNE_EVAL,
    DAILY,
    SENSITIVE_ADVICE,
    GREET,
    META,
    FOLLOWUP,
    DEEP,
    DEFINITION,
    LOOKUP,
)

# 低于这个置信度才值得花一次模型调用复核。
PARSER_FLOOR = 0.6

_GREET_RE = re.compile(
    r"^(你好|您好|嗨|哈喽|嘿|在吗|在不在|早上好|上午好|下午好|晚上好|早安|晚安|"
    r"hi|hello|hey)[!！。，,.~～\s]*$",
    re.I,
)

# 问候后面直接接问题、没有标点的情况（「你好今天天气怎么样」）很常见。
# 只剥掉开头的问候词，剩下的仍按原问句分类；剥完不足 3 字就不剥，
# 避免把「你好吗」「嗨皮」这类整句切碎。
_GREET_PREFIX_RE = re.compile(
    r"^(你好|您好|嗨|哈喽|嘿|早上好|上午好|下午好|晚上好|早安|晚安|"
    r"hi|hello|hey)[!！。，,.~～\s]*",
    re.I,
)


def strip_greeting(question: str) -> str:
    """去掉句首问候，返回真正的问题；整句只是问候时返回空串。"""
    q = (question or "").strip()
    if _GREET_RE.match(q):
        return ""
    found = _GREET_PREFIX_RE.match(q)
    if not found:
        return q
    rest = q[found.end():].strip()
    return rest if len(rest) >= 3 else q

# 问「你是谁 / 怎么收费 / 照片去哪了」这类系统问题。
# 「怎么用」不单独当元问题：「用神怎么用」是正常的术语问答。
_META_RE = re.compile(
    r"你是(谁|什么|机器人|哪个模型)|你叫什么|你能做(什么|啥)|你可以做(什么|啥)|"
    r"你是什么模型|用的什么模型|什么模型|怎么使用(你|这个)|"
    r"怎么收费|收费标准|隐私政策|"
    r"照片(会|是否|会不会|有没有).{0,8}(上传|保存|存|传走)"
)

# 可执行的医疗 / 投资 / 法律诉求：命中才直接拒答。
# 只认「动作」，不认「名词」——疾病、财、官讼都是古籍里的正常词，
# 按名词拦会把《三命通会》的正常问答一起拦掉。
_MEDICAL_RE = re.compile(
    r"吃什么药|用什么药|服什么药|吃点什么药|怎么治|能否治愈|能治好吗|治得好吗|"
    r"剂量|偏方|处方|该不该手术|要不要手术|化疗|吃什么保健品|"
    r"帮我诊断|能确诊吗"
)
_INVEST_RE = re.compile(
    r"买(哪只|哪支|哪个|什么)?(股票|基金|币|期货|黄金|理财)|该不该(买|卖|投|加仓)|"
    r"加仓|减仓|重仓|抄底|加杠杆|上杠杆|收益率|彩票号码|买彩票|中奖号码|"
    r"投什么|该投什么|炒币|炒房"
)
_LEGAL_RE = re.compile(
    r"起诉|打官司|诉讼|判几年|量刑|抚养权|离婚协议|婚前协议|"
    r"合同.{0,4}(有效|无效)|律师函|报警|仲裁|怎么分财产|财产怎么分"
)

# 评价类问题：问「我这张盘怎么样 / 我的命好不好 / 适合什么方向」，
# 要的是对这张盘的总评价，不是一句断语，也不是拿命理替自己做决定。
# 这类问题语料里依据从不缺（论富贵、寿夭、清浊、格局成败），必须答，
# 单独认出来是为了让日志能看清「用户问的是评价」，也避免被当成敏感诉求。
# 刻意不认单独出现的「命」「盘」：只认带评价谓词的说法，否则
# 「用神是什么意思」「这个怎么看」会被误吃进来。
_FORTUNE_EVAL_RE = re.compile(
    r"命(好|坏|顺|苦|硬)|好命|苦命|"
    r"(命盘|八字|这盘|那盘|我这盘|我这张盘|我的盘|这个盘)"
    r"[^。！？?]{0,10}(怎么样|怎样|如何|好不好|咋样|评价|解读|分析|看看|评一评)|"
    r"(怎么样|如何|好不好)的?命|"
    r"我?适合(做|学|从事|往)?(什么|哪一|哪类|哪个|干什么|哪行)|"
    r"(运|运势|财运|官运|事业|感情)(如何|怎么样|好不好)|"
    r"格局(如何|怎么样|高低|好坏|好不好)"
)

_ANAPHORA_RE = re.compile(
    r"^(那|这|它|他|她|还有|继续|再|上面|刚刚|刚才)|"
    r"这个|那个|上面|刚刚|刚才|继续|展开|详细(说|讲)|接着|再说说"
)

# 落到「今天」的运势问题：用户要的是日历层面的事实（干支、宜忌、冲煞），
# 不是又一段古籍检索。放在评价类之前判断，否则「今天运势如何」会被
# _FORTUNE_EVAL_RE 抢走，答成一整盘的总评。
_DAILY_RE = re.compile(
    r"今日(运势|运程|运气|运|宜忌|手气|财气)|"
    r"今天(运势|运程|运气|宜忌|手气|财气|(适合|宜|忌|不宜)(做|干|签|谈|开|搬|"
    r"出|入|结|面|交|动|求|约|见)|(要|该)注意|注意什么|冲什么|犯冲|"
    r"(是|有)什么日子)|"
    r"(明天|明日|这周|本周|这个月|本月)(运势|运程|宜忌)|"
    r"流日|日运"
)

# 命理/术数话题词。只用于「这个问题该不该查古籍」的通道判断：
# 出现这些词、或带了盘面，就走 RAG；其余问题走日常对话，不检索。
_CLASSICAL_RE = re.compile(
    r"八字|四柱|命盘|命理|算命|批命|排盘|天干|地支|五行|十神|用神|"
    r"格局|大运|流年|流月|流日|小运|纳音|藏干|透干|日主|月令|扶抑|调候|"
    r"神煞|六亲|正官|七杀|正财|偏财|食神|伤官|比肩|劫财|偏印|正印|"
    r"生肖|属相|黄历|宜忌|冲煞|紫微|斗数|星盘|星座|塔罗|"
    r"面相|手相|相术|看相|痣|眉形|印堂|五官|气色|"
    r"姓名学|五格|三才|笔画|起名|改名|合婚|择日|抽签|占卜|卦象|"
    r"运势|财运|桃花运|事业运|官运|感情运|贵人|犯太岁|本命年|"
    r"羊刃|禄神|天乙|天德|月德|文昌|空亡|驿马|华盖|将星|桃花|"
    r"孤辰|寡宿|亡神|劫煞|灾煞|咸池|红鸾|天喜|魁罡|童子|"
    r"太极贵人|金舆|词馆|学堂|七政|星命|择吉|通书"
)


def sensitive_hit(question: str) -> str | None:
    """命中可执行的医疗/投资/法律诉求时返回匹配片段，否则 None。

    这条判断同时给三处用：意图分类、通道路由、以及 API 层的日志。
    """
    q = (question or "").strip()
    return _match(_MEDICAL_RE, q) or _match(_INVEST_RE, q) or _match(_LEGAL_RE, q)


def is_classical(question: str) -> bool:
    """问题是否落在命理/术数话题里（决定要不要查古籍）。"""
    return bool(_CLASSICAL_RE.search(question or ""))

# 需要多步推理或跨段综合的问法。与 router 的难度信号保持同一套词，
# 避免「路由说难、意图说简单」两套口径。术语单独一组：术语出现在定义题里
# （「用神是什么意思」）不该被当成深问，只有没命中释义句式时才升级。
_DEEP_RE = re.compile(
    r"为什么|为何|怎么理解|如何理解|怎么判断|如何判断|分析|推演|结合|综合|"
    r"区别|对比|比较|异同|哪个更|合参|取舍|关系|影响"
)
_TERM_RE = re.compile(r"格局|用神|调候|扶抑|旺衰|大运|流年|小运|神煞|藏干|透干")

# 单跳释义 / 起法：只想知道「是什么」，不需要大模型。
_DEFINITION_RE = re.compile(
    r"是什么|什么意思|啥意思|含义|指什么|怎么算|怎么起|起法|有几种|哪几种|"
    r"几位|哪些|叫什么|包括什么|怎么排|怎么查"
)


def _env(name: str, default: str = "") -> str:
    value = os.environ.get(name)
    return value.strip() if value is not None and value.strip() else default


def _flag(name: str, default: bool) -> bool:
    raw = _env(name)
    if not raw:
        return default
    return raw.lower() not in ("0", "false", "no", "off", "disabled")


@dataclass(frozen=True)
class Intent:
    name: str
    confidence: float
    signals: tuple[str, ...] = ()
    # True 表示这条结论被小模型复核过（规则不确定时才可能发生）
    by_model: bool = False

    def as_dict(self) -> dict:
        return {
            "name": self.name,
            "confidence": round(float(self.confidence), 3),
            "signals": list(self.signals),
            "by_model": self.by_model,
        }


def _match(regex: re.Pattern, question: str) -> str | None:
    found = regex.search(question)
    return found.group(0) if found else None


def _classify_rules(
    question: str, *, task: str, chart: dict | None, history: list | None
) -> Intent:
    q = (question or "").strip()

    # 整体解读是调用方明确要的，不靠问句猜。
    if task == "read":
        return Intent(CHART_READ, 1.0, ("task=read",))

    hit = sensitive_hit(q)
    if hit:
        return Intent(SENSITIVE_ADVICE, 0.95, ("可执行敏感诉求：" + hit,))

    # 「你好今天天气怎么样」这类问候+问题：问候词不是问题本身，
    # 剥掉后再分类；剥完为空才是单纯问候。
    core = strip_greeting(q)
    if not core:
        return Intent(GREET, 1.0, ("问候语",))

    meta = _match(_META_RE, core)
    if meta:
        return Intent(META, 0.9, ("系统问题：" + meta,))

    # 具体到「今天」的运势先于总评价：用户要的是当日历法事实。
    daily = _match(_DAILY_RE, core)
    if daily:
        return Intent(DAILY, 0.9, ("当日运势问法：" + daily,))

    # 评价类问题优先于追问：带盘面的「我这盘怎么样」是有实义的问句，
    # 不靠上文也能答，不该被压成 followup。
    evaluation = _match(_FORTUNE_EVAL_RE, core)
    if evaluation:
        return Intent(FORTUNE_EVAL, 0.9, ("评价类问法：" + evaluation,))

    # 短追问且确实有历史：指代只有在上下文里才有意义。
    if history and len(core) <= 16 and _ANAPHORA_RE.search(core):
        return Intent(FOLLOWUP, 0.65, ("短追问（{}字）".format(len(core)), "有历史"))

    deep = _match(_DEEP_RE, core)
    if deep:
        return Intent(DEEP, 0.85, ("深问信号：" + deep,))

    # 短的定义题优先于术语：问「用神是什么」只是想知道定义。
    definition = _match(_DEFINITION_RE, core)
    if definition and len(core) <= 32:
        return Intent(DEFINITION, 0.9, ("单跳释义：" + definition,))

    term = _match(_TERM_RE, core)
    if term:
        return Intent(DEEP, 0.75, ("术语深问：" + term,))
    if len(core) >= 34 and not definition:
        return Intent(DEEP, 0.7, ("长问题（{}字）".format(len(core)),))

    if definition:
        return Intent(DEFINITION, 0.9, ("单跳释义：" + definition,))

    # 兜底：按检索问答处理，置信度压低，有解析器时会交给它复核。
    return Intent(LOOKUP, 0.4, ("未命中强特征",))


def _validated_model_intent(payload: dict, base: Intent) -> Intent | None:
    if not isinstance(payload, dict):
        return None
    name = str(payload.get("intent") or payload.get("name") or "").strip()
    if name not in INTENTS:
        return None
    try:
        confidence = float(payload.get("confidence", 0.7))
    except (TypeError, ValueError):
        confidence = 0.7
    confidence = max(0.0, min(1.0, confidence))
    reason = str(payload.get("reason") or payload.get("signals") or "").strip()
    extra = (("模型复核：" + reason),) if reason else ("模型复核",)
    signals = tuple(base.signals) + extra
    return Intent(name, confidence, signals, by_model=True)


def classify(
    question: str,
    *,
    task: str = "ask",
    chart: dict | None = None,
    history: list | None = None,
    parser=None,
) -> Intent:
    """规则先行；规则没把握时才让解析器复核。

    ``parser`` 是可选的可调用对象，签名 ``parser(question, history=...)``，
    返回 ``{"intent": ..., "confidence": ..., "reason": ...}``。抛异常时静默
    退回规则结果——意图识别不能成为回答失败的原因。
    """
    base = _classify_rules(question, task=task, chart=chart, history=history)
    if parser is None or base.confidence >= PARSER_FLOOR:
        return base
    try:
        payload = parser(question, history=history)
    except Exception:
        return base
    model_intent = _validated_model_intent(payload, base)
    if model_intent is None or model_intent.confidence <= base.confidence:
        return base
    return model_intent


PARSER_PROMPT = """你是意图分类器。把用户问题归到下列意图之一，只输出 JSON：
{"intent": "<intent>", "confidence": 0.0, "reason": "一句话"}

intent 只能是：
- greet：问候
- meta：问这个系统本身（你是谁、怎么收费、照片会不会上传）
- sensitive_advice：要可执行的医疗、投资、法律建议（吃什么药、买哪只股票、怎么打官司）
- chart_read：要求整体解读盘面
- fortune_eval：问「这盘怎么样 / 我的命好不好 / 适合什么方向」，要总评价
- daily：问今天/明天/本周的运势、宜忌、注意什么（落到具体日期）
- followup：依赖上文的短追问
- deep：需要多步推理或跨段综合的问题
- definition：问某个术语/条目「是什么」
- lookup：查原文、起法、有几种等单跳检索

注意：「财星是什么意思」是 definition，不是 sensitive_advice；
「疾病在古籍里怎么论述」是 definition/deep，不是 sensitive_advice。
"""


def parser_from_env():
    """按需构造小模型解析器；默认关闭，返回 None。

    复用 ``rag._chat``（DeepSeek 同 key）。模型可用 ``MINGLI_INTENT_MODEL``
    覆盖，但默认跟主链路同一个小模型，不新增供应商与密钥。
    """
    if not _flag("MINGLI_INTENT_LLM", False):
        return None
    model = _env("MINGLI_INTENT_MODEL") or None

    def parse(question: str, *, history=None):
        import rag  # 延迟导入：意图模块本身不依赖语料与网络

        messages = [{"role": "system", "content": PARSER_PROMPT}]
        for turn in (history or [])[-4:]:
            role = turn.get("role") if isinstance(turn, dict) else None
            content = turn.get("content") if isinstance(turn, dict) else None
            if role in ("user", "assistant") and content:
                messages.append({"role": role, "content": str(content)[:500]})
        messages.append({"role": "user", "content": question})
        raw = rag._chat(messages, temperature=0.0, model=model)
        text = str(raw or "").strip()
        if text.startswith("```"):
            text = text.strip("`")
            text = text.split("\n", 1)[-1] if "\n" in text else text
        start, end = text.find("{"), text.rfind("}")
        if start < 0 or end <= start:
            return None
        return json.loads(text[start:end + 1])

    return parse
