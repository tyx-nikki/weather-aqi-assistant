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
    print(json.dumps(report(), ensure_ascii=False, indent=2))
