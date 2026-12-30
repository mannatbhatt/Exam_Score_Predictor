"""Trains on SYNTHETIC data. Replace make_data() with a real dataset."""
import numpy as np, pandas as pd
from sklearn.linear_model import LinearRegression
from sklearn.model_selection import cross_val_predict, KFold

# name: (min, max)
FEATURES = {"hours_studied": (0, 10), "attendance": (40, 100), "sleep_hours": (3, 10),
            "previous_score": (20, 100), "assignments_done": (0, 100)}

def make_data(n=1000, seed=42):
    r = np.random.default_rng(seed)
    d = pd.DataFrame({k: r.uniform(a, b, n) for k, (a, b) in FEATURES.items()})
    d["score"] = (-8 + 2.5*d.hours_studied + .25*d.attendance + 1.2*d.sleep_hours
                  + .4*d.previous_score + .1*d.assignments_done + r.normal(0, 5, n)).clip(0, 100)
    return d

data = make_data()
X, y = data[list(FEATURES)], data.score
errors = np.abs(y - cross_val_predict(LinearRegression(), X, y, cv=KFold(5, shuffle=True, random_state=1)))
MAE, MARGIN = float(errors.mean()), float(errors.quantile(.9))
model = LinearRegression().fit(X, y)

def predict(row):
    values = pd.DataFrame([row])[list(FEATURES)].astype(float)
    score = float(np.clip(model.predict(values)[0], 0, 100))
    effects = {f: round(float(c*(values[f][0]-X[f].mean())), 1) for f, c in zip(FEATURES, model.coef_)}
    return {"score": round(score, 1), "low": round(max(0, score-MARGIN), 1),
            "high": round(min(100, score+MARGIN), 1),
            "risk": "High" if score < 50 else "Medium" if score < 65 else "Low",
            "effects": effects}
