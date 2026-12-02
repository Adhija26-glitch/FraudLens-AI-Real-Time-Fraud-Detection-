"""Transaction-network view: payee fan-in, forwarding legs and shared devices -> candidate mule rings."""
from collections import deque, defaultdict
import networkx as nx


class GraphTracker:
    def __init__(self, maxlen=15000):
        self.ev = deque(maxlen=maxlen)

    def add(self, r):
        self.ev.append(r)

    def snapshot(self, max_flagged=260, max_nodes=170):
        evs = list(self.ev)
        flagged = [e for e in evs if e["decision"] != "ALLOW"][-max_flagged:]
        if not flagged: return dict(nodes=[], edges=[], rings=[])
        payees = {e.get("payee_node", e["payee"]) for e in flagged}; senders = {e["sender"] for e in flagged}
        # forwarding legs: a payee that later acts as a sender
        extra = [e for e in evs if e["sender"] in payees and e["sender"] not in senders and e["amount"] >= 500][-120:]
        use = flagged + extra
        G = nx.Graph(); nodes = {}; edges = {}; dev_accounts = defaultdict(set)
        def node(i, kind, label, risk, amt):
            n = nodes.get(i)
            if n is None: nodes[i] = dict(id=i, kind=kind, label=label, risk=risk, amount=amt, count=1)
            else: n["risk"] = max(n["risk"], risk); n["amount"] += amt; n["count"] += 1
        for e in use:
            s, p = e["sender"], e.get("payee_node", e["payee"])
            node(s, "account", s, e["score"], e["amount"]); node(p, "merchant" if e.get("payee_kind") == "merchant" else ("account" if p.startswith("U") else "payee"), e.get("payee_name") or p, e["score"], e["amount"])
            k = (s, p, "pay"); ed = edges.get(k)
            if ed is None: edges[k] = dict(s=s, t=p, kind="pay", amount=e["amount"], count=1, decision=e["decision"], score=e["score"])
            else:
                ed["amount"] += e["amount"]; ed["count"] += 1; ed["score"] = max(ed["score"], e["score"])
                if e["decision"] == "BLOCK": ed["decision"] = "BLOCK"
            G.add_edge(s, p)
            if e.get("device"): dev_accounts[e["device"]].add(s)
        for d, accs in dev_accounts.items():
            if len(accs) >= 2:
                node(d, "device", d[-6:], 60, 0)
                for a in accs: edges[(d, a, "device")] = dict(s=d, t=a, kind="device", amount=0, count=1, decision="ALLOW", score=0); G.add_edge(d, a)
        rings = []
        indeg = defaultdict(set)
        for (s, p, k), ed in edges.items():
            if k == "pay": indeg[p].add(s)
        senders_all = {s for (s, p, k) in edges if k == "pay"}
        for comp in nx.connected_components(G):
            if len(comp) < 3: continue
            hubs = [n for n in comp if len(indeg.get(n, ())) >= 3]
            fwd = [n for n in hubs if n in senders_all]
            devs = [n for n in comp if nodes[n]["kind"] == "device"]
            if not (hubs or devs): continue
            amt = sum(ed["amount"] for (s, p, k), ed in edges.items() if k == "pay" and s in comp and p in comp)
            rings.append(dict(id=f"R{len(rings) + 1}", nodes=sorted(comp)[:40], size=len(comp), hubs=hubs[:6], forwarding=bool(fwd), shared_devices=len(devs),
                              amount=round(amt), risk=round(max(nodes[n]["risk"] for n in comp), 1),
                              kind="Mule ring (fan-in + pass-through)" if fwd else "Collector account (fan-in)" if hubs else "Shared-device cluster"))
        rings.sort(key=lambda r: (-r["forwarding"], -r["amount"]))
        in_ring = {n for r in rings[:8] for n in r["nodes"]}
        keep = sorted(nodes.values(), key=lambda n: (n["id"] not in in_ring, -n["risk"]))[:max_nodes]; ids = {n["id"] for n in keep}
        for n in keep: n["in_ring"] = n["id"] in in_ring; n["risk"] = round(n["risk"], 1); n["amount"] = round(n["amount"])
        es = [ed for ed in edges.values() if ed["s"] in ids and ed["t"] in ids]
        for ed in es: ed["amount"] = round(ed["amount"]); ed["score"] = round(ed["score"], 1)
        return dict(nodes=keep, edges=es, rings=rings[:8])
