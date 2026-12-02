"""Text models: payment-remark risk (feature) and scam-message scanner (UI tool)."""
import re, pickle
import numpy as np
from scipy.sparse import hstack
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import StratifiedKFold


def _clean(t):
    return re.sub(r"\s+", " ", str(t).lower().strip())


class RemarkModel:
    """Word n-gram TF-IDF + logistic regression over short payment remarks."""

    def __init__(self):
        self.vec = TfidfVectorizer(ngram_range=(1, 2), min_df=3, sublinear_tf=True)
        self.lr = LogisticRegression(C=2.0, max_iter=400, class_weight="balanced")
        self.cache = {}

    def fit(self, texts, y):
        X = self.vec.fit_transform([_clean(t) for t in texts]); self.lr.fit(X, y); self.cache = {}; return self

    def oof(self, texts, y, k=5, seed=0):
        texts = np.array([_clean(t) for t in texts], dtype=object); y = np.asarray(y); out = np.zeros(len(texts))
        for tr, te in StratifiedKFold(k, shuffle=True, random_state=seed).split(texts, y):
            v = TfidfVectorizer(ngram_range=(1, 2), min_df=3, sublinear_tf=True); Xtr = v.fit_transform(texts[tr])
            m = LogisticRegression(C=2.0, max_iter=400, class_weight="balanced").fit(Xtr, y[tr]); out[te] = m.predict_proba(v.transform(texts[te]))[:, 1]
        return out

    def risk_many(self, texts):
        if not len(texts): return np.zeros(0)
        return self.lr.predict_proba(self.vec.transform([_clean(t) for t in texts]))[:, 1]

    def risk(self, text):
        t = _clean(text)
        if not t: return 0.0
        r = self.cache.get(t)
        if r is None:
            r = float(self.lr.predict_proba(self.vec.transform([t]))[0, 1])
            if len(self.cache) < 20000: self.cache[t] = r
        return r


class ScamScanner:
    """Word 1-2gram + char 3-5gram TF-IDF logistic regression for SMS / chat scam messages."""

    def __init__(self):
        self.vw = TfidfVectorizer(ngram_range=(1, 2), min_df=2, sublinear_tf=True, token_pattern=r"(?u)\b[\w']+\b")
        self.vc = TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), min_df=3, sublinear_tf=True, max_features=60000)
        self.lr = LogisticRegression(C=8.0, max_iter=600)

    def fit(self, texts, y):
        t = [_clean(x) for x in texts]
        X = hstack([self.vw.fit_transform(t), self.vc.fit_transform(t)]).tocsr(); self.lr.fit(X, y); self.nw = len(self.vw.vocabulary_); return self

    def _X(self, texts):
        t = [_clean(x) for x in texts]; return hstack([self.vw.transform(t), self.vc.transform(t)]).tocsr()

    def predict_many(self, texts):
        return self.lr.predict_proba(self._X(texts))[:, 1]

    def explain(self, text, top=8):
        X = self._X([text]); p = float(self.lr.predict_proba(X)[0, 1])
        row = X[0].tocoo(); coef = self.lr.coef_[0]; names = self.vw.get_feature_names_out(); items = []
        for j, v in zip(row.col, row.data):
            if j < self.nw: items.append((names[j], float(coef[j] * v)))
        items.sort(key=lambda x: -abs(x[1]))
        return p, [dict(term=a, weight=round(b, 3)) for a, b in items[:top]]


def save(obj, path):
    with open(path, "wb") as f: pickle.dump(obj, f, protocol=4)


def load(path):
    with open(path, "rb") as f: return pickle.load(f)
