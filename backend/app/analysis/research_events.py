"""Evidence extraction for on-demand research, isolated from registered forward plans."""
from collections import Counter
import re
from . import extract_v43, llm_extract
from .extract import _source, _canonical, _identity

VERSION="research-events-1"
STOP=re.compile(r"终止|撤回|取消|折戟|告败")
LISTING=re.compile(r"分拆|上市申请|IPO|独立上市",re.I)
UNCONFIRMED=re.compile(r"未终止|并未|并非|未曾|没有终止|否认|辟谣|不实|传闻|网传|不排除|是否|澄清|不会终止|未撤回|未取消|暂缓|或将|可能|若|如果|[?？]")
PLANNED=re.compile(r"拟终止|拟撤回|考虑终止|拟取消")


def listing_stop(v,code,name):
    notice=v["source"].endswith("_announcement")
    title=v["title"]
    clean=re.sub(r"\s+","",title)
    issuer=re.sub(r"\s+","",name)
    if not (notice or code in clean or issuer and issuer!=code and issuer in clean):
        return None
    if not STOP.search(clean) or not LISTING.search(clean) or UNCONFIRMED.search(clean):
        return None
    if not ("分拆" in clean or "子公司" in clean or issuer and clean.startswith(issuer)):
        return None
    if re.search("终止收购|终止合作|终止协议|终止合同|取消终止",clean):
        return None
    proposed=bool(PLANNED.search(clean))
    stage="proposed" if proposed else "announced"
    # Keep unrelated subsidiaries separate even when both IPOs stop in one week.
    tail=clean.split("分拆")[-1].lstrip("“") if "分拆" in clean else clean
    entity=re.split(r"股份有限公司|创业板|科创板|上市|”|独立|终止|IPO|[0-9]",tail)[0]
    entity=re.sub(r"^(所属|控股|子公司)+","",entity) or clean
    return dict(_source(v),type="listing_stop",label="拟终止上市计划" if proposed else "上市计划终止",
                stage=stage,subject=name,target_company=name,action="终止上市计划",object=entity,
                quote=title,body_kind="title",numbers=(),weight=.4,extractor=VERSION,
                sentiment=-.2 if proposed else -.35,impact_strength=.55,duration_days=5,
                confidence=.95 if notice else .75,relevance=.9,
                _key=_canonical(title,name,code),_title=clean,_notice="",_url=_identity(v["url"]))


def dedup(events):
    # Reprints should not restart the decay clock. Preserve distinct dates for other types.
    from .align import timestamp
    kept=[]
    for e in sorted(events,key=lambda e:e["published_at"]):
        if e["type"]=="listing_stop":
            def related(x):
                if x["type"]!=e["type"] or x["target_company"]!=e["target_company"]:
                    return False
                if (timestamp(e["published_at"])-timestamp(x["published_at"])).days>=7:
                    return False
                a,b=(k["object"].removesuffix("子公司") for k in (x,e))
                return min(len(a),len(b))>=3 and (a.endswith(b) or b.endswith(a))
            prior=next((x for x in kept if related(x)),None)
            if prior:
                if prior["stage"]=="proposed" and e["stage"]=="announced":
                    kept.remove(prior)
                else:
                    continue
        kept.append(e)
    return kept


class Extractor:
    def __init__(self, budget=0):
        self.remaining=budget
        self.stats=Counter()

    def __call__(self,v,code,name):
        events,reasons=extract_v43.extract_version(v,code,name)
        stop=listing_stop(v,code,name)
        if stop:
            return [stop],[]
        if events or reasons or not v.get("body_hash") or v["source"] not in llm_extract.SOURCE_WEIGHT:
            return events,reasons
        events,reasons=llm_extract.extract_cached(v,code,name)
        if reasons==["llm_cache_miss"] and self.remaining:
            self.remaining-=1
            self.stats["requests"]+=1
            events,reasons=llm_extract.extract(v,code,name)
        if "llm_unavailable_or_invalid_evidence" in reasons:
            self.stats["failed"]+=1
            self.remaining=0
        self.stats["accepted"]+=len(events)
        return events,reasons
