import numpy as np, lightgbm as lgb


class ScoringModel:
    def __init__(self, art):
        self.booster = lgb.Booster(model_file=str(art / "model.txt"))
        self.features = self.booster.feature_name()

    def predict(self, vals):
        return float(self.booster.predict(np.asarray([vals], dtype=np.float64), num_threads=1)[0])

    def contrib(self, vals):
        arr = self.booster.predict(np.asarray([vals], dtype=np.float64), pred_contrib=True, num_threads=1)[0]
        return arr[:-1], float(arr[-1])
