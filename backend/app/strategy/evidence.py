"""Versioned evidence selection. Never mutate cached source rows or archived runs."""
import re
from collections import Counter
from ..analysis import signals
from .snapshot import digest, visible

VERSION = "verified_actor_v1"
EXTRACTOR = "actor-1.2"
SCHEMA = """CREATE TABLE IF NOT EXISTS event_roles(
 version_id TEXT, event_id TEXT, symbol TEXT, extractor_version TEXT, payload TEXT NOT NULL,
 PRIMARY KEY(version_id,event_id,symbol,extractor_version));"""
LOAN = re.compile(r"回购.{0,20}(?:贷款|授信)|(?:贷款|授信).{0,40}回购")
ISSUER = re.compile(r"[\(（](\d{6})(?:\.[A-Z]+)?[\)）]")
BANK = re.compile(r"([\u4e00-\u9fa5]{2,10}银行)(?:股份有限公司)?(?:[\u4e00-\u9fa5]{0,6}分行)?")
OTHER = re.compile(r"([A-Za-z]{3,}|[\u4e00-\u9fa5]{2,12})(?:拟|将|已)?回购(?:其|股东所持)")


def attribution(e, code, name):
    title, quote = e.get("title") or "", e.get("quote") or ""
    text = re.sub(r"\s+", "", title + "。" + quote)
    subject = e.get("subject") or e.get("target_company")
    actor = code if subject in (name,code) else subject
    lender = beneficiary = reason = None
    role = "actor" if actor==code else "unverified"
    if e.get("type")=="buyback":
        issuer = ISSUER.search(text)
        if LOAN.search(text):
            # The entity receiving credit is the potential buyer. The credit provider is not.
            borrower = re.split(r"(?:近日)?(?:获|取得|收到|向)",text,1)[0]
            bank = BANK.search(re.split(r"获|取得|收到|向",text,1)[-1])
            member = name.endswith("银行") and re.search(
                rf"(?:获|取得|收到|向|由){re.escape(name)}|{re.escape(name)}.{{0,16}}(?:分行|提供|出具|发放|授信)",text)
            lender = code if member else bank.group(1) if bank else None
            actor = issuer[1] if issuer else code if name in borrower and not member else None
            if member and actor==code:
                actor = None
            beneficiary = actor
            role = "lender" if member else "actor" if actor==code else "unverified"
            if role!="actor":
                reason = "ACTOR_MISMATCH" if member or actor else "ACTOR_UNKNOWN"
        elif (other:=OTHER.search(text)) and other[1] not in ("公司","本公司",name) and name not in other[1]:
            actor, role, reason = other[1], "third_party", "ACTOR_MISMATCH"
        elif issuer and issuer[1]!=code and not re.search(re.escape(name)+r"(?:拟|将|已|计划)?回购",text):
            actor, role, reason = issuer[1], "third_party", "ACTOR_MISMATCH"
        elif re.search(re.escape(name)+r"(?:股份有限公司)?(?:拟|将|已|计划|首次|累计)?回购",text):
            actor, role = code, "actor"
        elif not (name in text or code in text or (e.get("source") or "").endswith("_announcement")):
            role, reason = "unverified", "ACTOR_UNKNOWN"
    if not reason and actor and actor!=code and e.get("type")=="buyback":
        reason = "ACTOR_MISMATCH"
    if not reason and e.get("type")=="buyback" and actor is None:
        reason = "ACTOR_UNKNOWN"
    # Conservative exact-fact clustering keeps separate stages and reporting dates.
    span = quote or title
    fact = re.sub(r"[\s，,。！？：:；;]", "", span)
    cluster = digest([code,actor,e.get("type"),e.get("stage"),(e.get("published_at") or "")[:10],
                      e.get("numbers"),fact or e.get("id")])
    return dict(actor=actor,beneficiary=beneficiary,lender=lender,role=role,
                evidence_span=span,cluster_id=cluster,reason=reason,
                decision="exclude" if reason else "accept")


def select(row, visibility="reconstructed", policy=VERSION):
    day,code = row["date"],row["code"]
    strict = visibility=="strict"
    accepted, audit, clusters = [], [], {}
    for n,e in enumerate(row["events"]):
        role = attribution(e,code,row["name"])
        exact = visible(e,day,True)
        reasons = []
        if strict and not exact:
            reasons.append("NOT_SEEN_AT_CUTOFF")
        elif not strict and policy==VERSION and not visible(e,day):
            reasons.append("TIME_UNAVAILABLE")
        if policy==VERSION:
            if role["reason"]:
                reasons.append(role["reason"])
            if role["cluster_id"] in clusters:
                reasons.append("DUPLICATE")
        if not reasons:
            clusters.setdefault(role["cluster_id"], e["version_id"])
            accepted.append(e)
        audit.append(dict(ordinal=n,event_id=e["id"],version_id=e["version_id"],title=e["title"],
                          representative=clusters.get(role["cluster_id"]),original_sentiment=e.get("sentiment"),
                          missing_fields=[k for k in ("published_at","seen_at","version_effective_at","source","quote") if not e.get(k)],
                          weight=e["effective_weight"],published_at=e.get("published_at"),seen_at=e.get("seen_at"),
                          effective_at=e.get("version_effective_at"),source=e.get("source"),url=e.get("url"),
                          strict_visible=exact,accepted=not reasons,reasons=reasons,**role))
    bar = row["bar"]
    limit = "original" if bar.get("upper") and bar.get("lower") else "estimated" if bar.get("estimated_limits") else "missing"
    manifest = dict(cutoff_at=day+"T15:00:00+08:00",visibility_mode=visibility,role_policy=policy,
                    role_version=EXTRACTOR,batch=row.get("batch"),symbol=code,limits=limit,events=audit,raw_input_hash=row.get("input_hash"),
                    path_hash=row.get("path_hash"),model_version=row.get("model_version"))
    out = dict(row,events=accepted,evidence_manifest=manifest,strict=strict)
    if "references" in row:
        keys = {(e["id"],e["version_id"]) for e in accepted}
        out["references"] = [e for e in row["references"] if (e["id"],e["version_id"]) in keys]
    if len(accepted)!=len(audit):
        out["excluded_events"] = [e for e,a in zip(row["events"],audit) if not a["accepted"]]
        if not row.get("forecast"):
            raise ValueError(day+" 缺少可复算的方向输入")
        calc = signals.fuse(row["forecast"],signals.aggregate(accepted),5)
        out["original_scores"] = {k:row.get(k) for k in ("p","S","I","D")}
        out.update({k:calc[k] for k in ("p","S","I","D","p0")})
        out.pop("recalculation",None)
    manifest["selected_hash"] = digest([manifest,[(e["id"],e["sentiment"]) for e in accepted],out.get("p")])
    return out


def prepare(rows,cfg):
    selected = []
    for r in rows:
        if r["date"] > cfg.end:
            continue
        out = select(r,cfg.visibility_mode,cfg.role_policy)
        manifest = out["evidence_manifest"]
        manifest["limits_mode"] = "original" if cfg.strict_limits else "allow_estimated"
        manifest["selected_hash"] = digest([manifest,r["bar"],r.get("index")])
        selected.append(out)
    return selected


def qualification(days):
    manifests = [d["snapshot"]["evidence_manifest"] for d in days]
    events = [e for r in manifests for e in r["events"]]
    return dict(total=len(events),accepted=sum(e["accepted"] for e in events),
                strict_visible=sum(e["strict_visible"] for e in events),
                exclusions=dict(Counter(x for e in events for x in e["reasons"])),
                limits=dict(Counter(r["limits"] for r in manifests)),mode="historical",
                changed_days=[d["date"] for d in days if "original_scores" in d["snapshot"]])


def record(db,rows):
    import json
    roles = {}
    for row in rows:
        for e in row["evidence_manifest"]["events"]:
            key = (e["version_id"],e["event_id"],row["code"],EXTRACTOR)
            roles[key] = json.dumps({k:e[k] for k in ("actor","beneficiary","lender","role","reason","decision","evidence_span","cluster_id")},ensure_ascii=False)
    db.executemany("INSERT OR IGNORE INTO event_roles VALUES(?,?,?,?,?)", [(*k,v) for k,v in roles.items()])
