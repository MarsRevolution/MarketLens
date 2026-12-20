"""Extract scored, source-linked events from immutable article versions."""
import hashlib
import re
import unicodedata
from datetime import timedelta
from difflib import SequenceMatcher
from urllib.parse import urlsplit

from .align import availability, boundary, previous_session, resolve_session, timestamp

RULE_VERSION = "v4.3"
BODY_WEIGHT = {"body": 1.0, "full": 1.0, "summary": 0.7, "title": 0.4}
SOURCE_WEIGHT = {"cninfo_announcement": 1.0, "eastmoney_announcement": 1.0,
                 "eastmoney_news": 0.8, "sina_news": 0.8, "thepaper_news": 0.8, "cnstock_news": 0.8, "tavily_news": 0.8, "eastmoney_guba": 0.3,
                 "xueqiu_discussion": 0.3, "taoguba_discussion": 0.3}
SOURCE_ORDER = {"cninfo_announcement": 3, "eastmoney_announcement": 2, "eastmoney_news": 1}
ACTIONS = tuple((kind, re.compile(pattern), value) for kind, pattern, value in (
    ("contract", r"(?:签订|签署)(?:了|的)?[^。；，]{0,26}(?:合同|协议)|(?:合同|协议)[^。；，]{0,8}(?:签订|签署)|中标", 1),
    ("earnings", r"业绩预增|(?:净利润|净利)(?:\s*[\d.,]+\s*(?:亿元|万元|元)\s*[，,]\s*)?(?:预计|同比|较上年同期|将)?(?:增长|上升|预增|增加|扭亏)", 1),
    ("earnings", r"业绩预降|(?:净利润|净利|业绩)(?:\s*[\d.,]+\s*(?:亿元|万元|元)\s*[，,]\s*)?(?:预计|同比|较上年同期|将)?(?:下降|减少|下滑|亏损)|预亏", -1),
    ("dividend", r"(?:每股|每\s*10\s*股)\s*(?:派发|派现|现金红利|现金分红|派息)[^。；，]{0,20}\d+(?:\.\d+)?\s*元|现金分红派息方案", 0.5),
    ("buyback", r"回购[^。；，]{0,16}(?:股份|股票)|股份回购|实施回购|完成回购", 1),
    ("disposal", r"(?:出售|转让|处置)[^。；，]{0,24}(?:股份|股权)", 0),
    ("reduction", r"减持(?:股份|股票|计划)?", -1),
    ("regulation", r"处罚决定|行政处罚|立案(?:调查)?|监管警示", -1),
    ("cost", r"(?:成本|费用)[^。；，]{0,12}(?:上升|上涨|增加)", -0.5),
    ("business", r"投产|产能扩张|获得许可|产品获批|获批上市", 0.5),
    ("innovation", r"技术突破|研发成功|获得专利", 0.5),
    ("capital", r"增持股份|增持股票|完成并购", 0.5),
    ("risk", r"债务违约|资金链断裂|供应中断|停产|出口限制|出口管制", -1),
    ("notice", r"召开.{0,18}(?:股东大会|股东会).{0,4}通知|董事会会议通知", 0),
))
LABELS = {"contract": "合同", "earnings": "业绩", "dividend": "现金分红", "buyback": "回购", "reduction": "减持",
          "disposal": "对外股权处置", "regulation": "监管", "cost": "成本", "notice": "会议通知", "business": "经营", "innovation": "技术创新", "capital": "资本运作", "risk": "风险"}
UNVERIFIED = re.compile(r"网传|传闻|据传|或将|尚待核实|未经证实")
NEGATED = re.compile(r"(?:尚未|并未|从未|未曾|尚无|并无|不存在|没有|未|不再|取消|终止|撤回|撤销|解除|否认)"
                     r"[^，,。；;]{0,12}$")
PROPOSED = re.compile(r"拟|计划|预计|可能|有望|筹划|意向|预增|预降|预亏")
COMPLETED = re.compile(r"已完成|实施完毕|完成回购|完成减持|履行完毕")
NUMBER = re.compile(r"(?:\d+\.\d+|\d+)(?:亿元|万元|元|万股|股|%|吨)")
NOTICE_ID = re.compile(r"公告编号\s*[:：]?\s*([0-9]{4}[-－][0-9]{2,4})")


def _source(version: dict) -> dict:
    result = {key: version[key] for key in
            ("version_id", "intel_id", "title", "source", "url", "body_kind",
             "published_at", "seen_at", "time_precision")}
    if version.get("reconstructed_available_at"):
        result["reconstructed_available_at"] = version["reconstructed_available_at"]
        result["evidence_quality"] = "publisher_body_reconstruction_not_verified_original"
    return result


def _identity(url: str) -> str:
    try:
        value = urlsplit(url)
    except ValueError:
        return ""
    if value.hostname and value.path.strip("/") and not value.path.endswith("/notices/"):
        return value.hostname.removeprefix("www.") + value.path.rstrip("/")
    return ""


def _canonical(clause: str, name: str, code: str) -> str:
    clause = unicodedata.normalize("NFKC", clause)
    for word in (name, code, "本公司", "公司", "公告称", "发布公告", "公告", "与", "已"):
        if word:
            clause = clause.replace(word, "")
    clause = re.sub(r"签订|签署", "签约", clause)
    return re.sub(r"[^\w%]", "", clause)


def _extract_version(version: dict, code: str, name: str) -> tuple[list[dict], list[str]]:
    title, body = version["title"], version["clean_content"]
    source = version["source"]
    if source not in SOURCE_WEIGHT or version["body_kind"] not in BODY_WEIGHT:
        return [], ["unsupported_evidence"]
    mentions = re.compile(rf"(?<![0-9]){code}(?![0-9])" + (f"|{re.escape(name)}" if name else ""))
    issuer_document = source.endswith("_announcement")
    document_matches = issuer_document or bool(mentions.search(title))
    candidates, exclusions = [], []
    sections = [(body, version["body_kind"]), (title, "title")]
    for text, kind in sections:
        for sentence in re.split(r"[。！？；\n]", text):
            quote = sentence.strip()
            if not quote:
                continue
            for clause in re.split(r"[，,](?![0-9]|\s*同比(?:增长|下降|上升|下滑|减少|增加))", quote):
                for event_type, pattern, base in ACTIONS:
                    hit = pattern.search(clause)
                    if hit is None:
                        continue
                    before, after = clause[:hit.start()], clause[hit.end():]
                    # An explicit other issuer in the action clause overrides article-level association.
                    other = re.search(r"(?:[0-9]{6}\.(?:SH|SZ|BJ)|(?:SH|SZ|BJ)[0-9]{6}|[\u4e00-\u9fff]{2,}股份有限公司)", before, re.I)
                    if (other and not mentions.search(other.group())) or not (document_matches or mentions.search(before)):
                        exclusions.append("unverified_subject")
                        continue
                    if (UNVERIFIED.search(clause) or NEGATED.search(before)
                            or re.match(r"\s*(?:已|被)?(?:终止|取消|撤销|解除|尚未生效)", after)):
                        exclusions.append("unverified_event")
                        continue
                    # A target issuer selling another company's shares is an asset
                    # disposal, not a reduction of the target issuer's own shares.
                    if event_type == "reduction" and mentions.search(before):
                        object_company = re.search(r"[\u4e00-\u9fff]{2,}(?:股份有限公司|有限公司|集团|股份|公司)", after)
                        if object_company and not mentions.search(object_company.group()):
                            event_type, base = "disposal", 0
                    stage = "proposed" if PROPOSED.search(before + hit.group()) else "completed" if COMPLETED.search(clause) else "announced"
                    score = base * 0.5 if stage == "proposed" and abs(base) == 1 else base
                    sentiment = None if event_type == "disposal" else score
                    nums = tuple(NUMBER.findall(unicodedata.normalize("NFKC", clause)))
                    evidence = _source(version)
                    evidence["body_kind"] = kind
                    candidates.append({
                        **evidence, "quote": quote, "type": event_type, "stage": stage,
                        "label": LABELS[event_type], "sentiment": sentiment,
                        "subject": name or code, "target_company": name or code,
                        "action": hit.group(),
                        "object": (after.strip() if event_type == "disposal" else (before + after).strip()),
                        "impact_strength": abs(score) if sentiment is not None else None,
                        "duration_days": None, "numbers": nums,
                        "weight": round(SOURCE_WEIGHT[source] * BODY_WEIGHT[kind], 4),
                        "_key": _canonical(clause, name, code),
                        "_title": _canonical(title, name, code),
                        "_notice": (NOTICE_ID.search(title + body) or ("", ""))[1].replace("－", "-"),
                        "_url": _identity(version["url"]),
                    })
    return candidates, sorted(set(exclusions))


def _same_fact(left: dict, right: dict) -> bool:
    if any(left[key] != right[key] for key in ("type", "stage", "sentiment")):
        return False
    if left.get("lifecycle_id") and left.get("lifecycle_id")==right.get("lifecycle_id"):
        # An explicit plan is shared across updates, but different numbers
        # can represent a genuinely new progress disclosure.
        if left['numbers'] and left['numbers']==right['numbers']:
            return True
    if left["numbers"] and right["numbers"] and left["numbers"] != right["numbers"]:
        return False
    a, b = left["_key"], right["_key"]
    same_document = (left["intel_id"] == right["intel_id"]
                     or bool(left["_url"] and left["_url"] == right["_url"])
                     or bool(left["_notice"] and left["_notice"] == right["_notice"]))
    if not same_document and abs((left["_published_day"] - right["_published_day"]).days) > 1:
        return False
    if a == b or (min(len(a), len(b)) >= 6 and (a in b or b in a)):
        return True
    if same_document and (a in right["_title"] or b in left["_title"]) and (
        left["body_kind"] == "title" or right["body_kind"] == "title"
    ):
        # A headline often omits modifiers that the article body adds.
        return min(len(a), len(b)) >= 6 and SequenceMatcher(None, a, b).ratio() >= 0.72
    return min(len(a), len(b)) >= 8 and SequenceMatcher(None, a, b).ratio() >= 0.83


def _quality(event: dict) -> tuple:
    return (-event["weight"], -SOURCE_ORDER.get(event["source"], 0), event["_available"], event["version_id"])


def collect_events(code: str, name: str, day: str, sessions: list[str], versions: list[dict],
                   visible_at, *, forecast_since=None, historical=False, fallback=None, extractor=None) -> dict:
    prior = previous_session(day, sessions)
    forecasting = forecast_since is not None
    cutoff = visible_at if forecasting else boundary(day)
    lower = forecast_since if forecasting else boundary(prior) if prior else cutoff
    def in_window(value):
        return lower <= value and (value <= cutoff if forecasting else value < cutoff)
    review, grouped = [], []
    for version in versions:
        seen = timestamp(version["historical_available_at"] if historical else version["seen_at"])
        if seen > visible_at:
            continue
        available, reason = (seen, None) if historical else availability(version)
        if reason:
            if lower <= seen <= visible_at or version["published_at"][:10] == day:
                review.append({**_source(version), "reason": reason})
            continue
        if available > visible_at:
            continue
        events, exclusions = (extractor or _extract_version)(version, code, name)
        if fallback and in_window(available) and not events and not exclusions:
            events, exclusions = fallback(version, code, name)
        if in_window(available):
            review.extend({**_source(version), "reason": reason} for reason in exclusions)
            if forecasting and not events and not exclusions:
                review.append({**_source(version), "reason": "no_rule_match"})
        if not forecasting and available >= cutoff and available.date().isoformat() == day:
            review.append({**_source(version), "reason": "after_close",
                           "available_at": available.isoformat(),
                           "session": resolve_session(available, sessions)})
        for event in events:
            event.update(_available=available, _published_day=timestamp(version["published_at"]).date())
            grouped.append(event)

    clusters = []
    for event in sorted(grouped, key=lambda item: (item["_available"], item["version_id"])):
        cluster = next((items for items in clusters if _same_fact(items[0], event)), None)
        if cluster is None:
            clusters.append([event])
        else:
            cluster.append(event)
    events = []
    for items in clusters:
        first = items[0]
        available = first["_available"]
        if not (forecasting or prior) or not in_window(available):
            continue
        eligible = [item for item in items if in_window(item["_available"])]
        strongest = min(eligible, key=_quality)
        fingerprint = f"{code}|{first['version_id']}|{first['type']}|{first['stage']}|{first['_key']}"
        ref = "E" + hashlib.sha256(fingerprint.encode("utf-8")).hexdigest()[:16]
        event = {key: value for key, value in strongest.items() if not key.startswith("_")}
        event.update(id=ref, ref=ref, session=resolve_session(available, sessions) if forecasting else day,
                     affects_next_session=forecasting and (available.date().isoformat() not in sessions
                                           or available >= boundary(available.date().isoformat())),
                     available_at=available.isoformat(),
                     time_precision=first["time_precision"] if available == first["_available"] else strongest["time_precision"],
                     reaction_at=(available + timedelta(minutes=1)).isoformat()
                     if first["time_precision"] == "minute" else available.isoformat(),
                     sources=list({item["version_id"]: _source(item) for item in eligible}.values()))
        events.append(event)
    scored = [item for item in events if item["sentiment"] is not None]
    weight = sum(item["weight"] for item in scored)
    score = 100 * sum(item["weight"] * item["sentiment"] for item in scored) / weight if weight else None
    return {"events": events, "candidates": review, "score": score,
            "positive_count": sum(item["sentiment"] > 0 for item in scored),
            "negative_count": sum(item["sentiment"] < 0 for item in scored),
            "neutral_count": sum(item["sentiment"] == 0 for item in scored)}
