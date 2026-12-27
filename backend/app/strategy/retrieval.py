"""Time-filtered hybrid retrieval. No embeddings or prompts leave this process."""
import math
import os
import re
from collections import Counter
from functools import lru_cache
from pathlib import Path
from datetime import date

import numpy as np
from .snapshot import digest, visible

# Fixed finance lexicon, independent of evaluation-period returns.
TOPICS = (
 "减持 套现 抛售 被动卖出 持股下降 股东退出 供给压力 解禁",
 "增持 买入 持股上升 回购 注销股份 提振信心",
 "业绩 盈利 净利 扭亏 增长 营收 超预期 利润增加",
 "亏损 业绩下滑 盈利下降 减值 预亏 业绩预减 收入下降",
 "分红 派息 股息 现金红利 权益分派 送转 除权",
 "诉讼 仲裁 司法 冻结 纠纷 被告 执行",
 "处罚 监管 违规 立案 调查 警示函 问询 违法",
 "退市 终止上市 风险警示 停牌 暂停上市 禁买",
 "违约 逾期 偿付 流动性风险 债务 偿债困难 资金紧张",
 "中标 签约 合同 订单 采购 项目 落地",
 "投资 扩产 产能 建设 投产 基地",
 "定增 融资 增发 配股 稀释 募集资金",
 "收购 合并 重组 并购 资产转让 出售",
 "质押 担保 抵押 解除质押",
 "不良贷款 拨备 息差 信贷 银行 资产质量",
 "波动 回撤 下跌 止损 风控 抛压 分歧",
 "利好 上涨 看多 突破 放量 强势",
 "利空 风险 看空 弱势 下行 跌破",
 "公告 季报 年报 财报 审计 披露 定期报告",
 "董事 高管 辞职 离任 换届 任命 股东会",
)


def tokens(text):
    return [s[i:i+2] for s in re.findall(r"[\u4e00-\u9fffA-Za-z0-9]+",text.lower()) for i in range(len(s)-1)]


@lru_cache(1)
def projection():
    # LSA over synonym contexts, with additional shared document contexts.
    corpus = list(TOPICS)+[TOPICS[i]+" "+TOPICS[j] for i,j in
        ((0,17),(3,17),(6,7),(7,17),(8,13),(2,16),(4,18),(1,16),(5,6),(14,8),(9,10),(11,12),(15,17))]
    vocab = sorted(set(tokens(" ".join(corpus))))
    counts = [Counter(tokens(x)) for x in corpus]
    matrix = np.array([[c[k] for k in vocab] for c in counts],dtype=float)
    idf = np.log((1+len(corpus))/(1+(matrix>0).sum(axis=0)))+1
    _,_,vt = np.linalg.svd(matrix*idf,full_matrices=False)
    return {term:vt[:20,i]*idf[i] for i,term in enumerate(vocab)}


@lru_cache(1)
def model():
    directory = os.getenv("V5_EMBEDDING_DIR")
    if not directory:
        return None, "finance-lsa-"+digest(TOPICS)[:12]
    import hashlib
    from sentence_transformers import SentenceTransformer
    root = Path(directory).resolve(strict=True)
    h = hashlib.sha256()
    for p in sorted(root.rglob("*")):
        if p.is_file() and p.suffix in (".json",".safetensors",".txt",".bin"):
            with p.open("rb") as f:
                for block in iter(lambda:f.read(1048576),b""):
                    h.update(block)
    return SentenceTransformer(str(root), local_files_only=True, trust_remote_code=False), "local-"+h.hexdigest()


@lru_cache(8192)
def embed(text):
    encoder, _ = model()
    if encoder is not None:
        return encoder.encode(text,normalize_embeddings=True,show_progress_bar=False)
    basis = projection()
    vector = sum((basis[t] for t in set(tokens(text)) if t in basis),np.zeros(20))
    return vector/(np.linalg.norm(vector) or 1)


def search(history, cases, rules):
    row = history[-1]
    day,code = row["date"],row["code"]
    facts = {}
    for x in history[-20:]:
        if x["code"]!=code or x["date"]>day:
            continue
        for e in x.get("references",x["events"]):
            if e.get("code",code)==code and visible(e,day,strict=row.get("strict",False)):
                facts[e.get("version_id") or e["id"]] = e
    active = [v for v in rules if v["code"] in ("*",code) and v["from"]<=day<=v["to"]]
    settled = [v for v in cases if v["code"]==code and v["date"]<day]
    query = " ".join([row.get("name",""),"开仓 风险 负面公告 监管 减持 业绩下滑 违约 退市",
                     "波动 回撤" if (row.get("sigma") or 0)>.04 else "",
                     *[e.get("label","") for e in facts.values() if e.get("available_at","")[:10]==day]])
    candidates = [("公告" if e.get("verified") else "新闻",e) for e in facts.values()]
    candidates += [("制度",x) for x in active]+[("案例",x) for x in settled]
    texts = [" ".join(str(doc.get(k) or "") for k in ("title","quote","description","label","reason"))[:800] for _,doc in candidates]
    counts = [Counter(tokens(x)) for x in texts]
    df = Counter(t for c in counts for t in c)
    avg = sum(sum(c.values()) for c in counts)/(len(counts) or 1) or 1
    q, qterms = embed(query),set(tokens(query))
    scored = []
    for (kind,doc),text,count in zip(candidates,texts,counts):
        cosine = float(np.clip(q@embed(text),-1,1))
        bm = sum(math.log(1+(len(counts)-df[t]+.5)/(df[t]+.5))*count[t]*2.2/
                 (count[t]+1.2*(.25+.75*sum(count.values())/avg)) for t in qterms & count.keys())
        age = (date.fromisoformat(day)-date.fromisoformat((doc.get("available_at") or doc.get("date") or day)[:10])).days
        decay = 2**(-age/(90 if doc.get("label")=="业绩" or kind=="案例" else 3))
        score = .50*cosine+.22*bm/(bm+2)+.16*decay+.12*bool(doc.get("verified"))
        scored.append(dict(kind=kind,id=doc["id"],cosine=cosine,bm25=bm,score=score,document=doc))
    scored.sort(key=lambda x:(-x["score"],x["id"]))
    return dict(model=model()[1],query=query,items=scored)
