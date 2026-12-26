"""Small hand-labelled regression set, not an independent evaluation of model answers."""
import json

from knowledge import CARDS, retrieve

# Label by the unique paragraph, since multiple rules live in core.py.
CASES = [
    ("早晚温差大怎么穿", 0), ("分层穿衣的好处", 0), ("雨天骑行怎么带雨具", 1),
    ("骑自行车下雨了怎么办", 1), ("雨天骑单车能撑伞吗", 1), ("晚上回来会冷吗", 2),
    ("要穿啥", 2), ("风大带外套吗", 2), ("跑步看空气质量吗", 3),
    ("颗粒物影响跑步吗", 3), ("空气指数怎么算", 3), ("为什么没有合适的时间", 4),
    ("为什么这段时间不适合跑步", 4), ("连续运动时段如何选择", 4),
    ("出门需要带伞吗", 5), ("多少风速不能骑行", 5), ("降水概率多高带雨具", 5),
    ("警报和历史新闻一样吗", 6), ("预警未核实是什么意思", 6),
    ("有没有推荐的电影", None), ("明天我想吃什么", None), ("量子力学", None),
    ("洗衣机怎么修", None), ("明天能看电影吗", None),
]


PARAPHRASES = [
    ("早出晚归如何增减衣物",0), ("两轮车碰上阵雨怎么办",1), ("户外锻炼能安排多久",4),
    ("低温时怎么搭衣服",0), ("天冷出门要多带一层吗",2), ("防雨装备怎么选",1),
    ("慢跑时要避开污染严重的时间吗",3), ("为什么时间不够没法运动",4),
    ("今天的电影",None), ("想买电脑",None), ("如何换轮胎",None), ("周末吃什么",None)
]


def semantic_report():
    from semantic import hybrid, dense, MODEL
    labels = {item[1]:i for i,item in enumerate(CARDS)}
    result = {"model":MODEL}
    for group, cases in (("regression",CASES),("paraphrases",PARAPHRASES)):
        rows = []
        for question, expected in cases:
            sparse = retrieve(question)
            hits = hybrid(question,CARDS,sparse)
            scores = dense(question,CARDS)
            rows.append(dict(question=question, expected=expected, lexical=[labels[h["text"]] for h in sparse],
                             dense=[i for i,v in scores if v>=.53], hybrid=[labels[h["text"]] for h in hits]))
        positive = [r for r in rows if r["expected"] is not None]
        negative = [r for r in rows if r["expected"] is None]
        stats = {mode:dict(top1=sum(r["expected"] in r[mode][:1] for r in positive),
                           top3=sum(r["expected"] in r[mode][:3] for r in positive),
                           rejected=sum(not r[mode] for r in negative)) for mode in ("lexical","dense","hybrid")}
        result[group] = dict(positive=len(positive),negative=len(negative),stats=stats,rows=rows)
    return result


def report():
    labels = {item[1]:i for i,item in enumerate(CARDS)}
    result = {}
    for name, expand in (("tfidf",False), ("expanded",True)):
        rows = []
        for question, expected in CASES:
            retrieved = [labels[r["text"]] for r in retrieve(question, expand=expand)]
            rows.append(dict(question=question, expected=expected, retrieved=retrieved))
        positive = [r for r in rows if r["expected"] is not None]
        negative = [r for r in rows if r["expected"] is None]
        result[name] = dict(positive=len(positive), negative=len(negative),
                            top1=sum(r["expected"] in r["retrieved"][:1] for r in positive),
                            top3=sum(r["expected"] in r["retrieved"] for r in positive),
                            rejected=sum(not r["retrieved"] for r in negative), cases=rows)
    return result


if __name__ == "__main__":
    import argparse
    cli = argparse.ArgumentParser()
    cli.add_argument("--semantic",action="store_true")
    print(json.dumps(semantic_report() if cli.parse_args().semantic else report(), ensure_ascii=False, indent=2))
