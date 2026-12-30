"""ML basics: model comparison, classification and clustering (synthetic data)."""
from sklearn.cluster import KMeans
from sklearn.ensemble import RandomForestRegressor
from sklearn.linear_model import LinearRegression, LogisticRegression
from sklearn.metrics import confusion_matrix, mean_absolute_error, mean_squared_error, r2_score
from sklearn.model_selection import cross_val_predict, KFold
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.tree import DecisionTreeRegressor
import pandas as pd
import model as m

cv = KFold(5, shuffle=True, random_state=1)

comparison, sample = [], []
for name, est in [("Linear regression", LinearRegression()),
                  ("Decision tree", DecisionTreeRegressor(max_depth=5, random_state=0)),
                  ("Random forest", RandomForestRegressor(n_estimators=60, random_state=0))]:
    p = cross_val_predict(est, m.X, m.y, cv=cv)
    comparison.append({"name": name, "mae": round(mean_absolute_error(m.y, p), 2),
                       "rmse": round(mean_squared_error(m.y, p) ** .5, 2), "r2": round(r2_score(m.y, p), 3)})
    if not sample:
        sample = [[round(float(a), 1), round(float(b), 1)] for a, b in zip(m.y[:150], p[:150])]

# Classification: will the score be below 50?
fail = (m.y < 50).astype(int)
clf = make_pipeline(StandardScaler(), LogisticRegression())
confusion = confusion_matrix(fail, cross_val_predict(clf, m.X, fail, cv=cv)).tolist()
clf.fit(m.X, fail)

# Clustering: three groups with similar habits, named by average predicted score
km = make_pipeline(StandardScaler(), KMeans(3, n_init=10, random_state=0)).fit(m.X)
labels = km.predict(m.X)
order = sorted(range(3), key=lambda i: m.model.predict(m.X[labels == i]).mean())
NAMES = dict(zip(order, ["Needs support", "Developing", "Doing well"]))

def student(features):
    row = pd.DataFrame([features])[list(m.FEATURES)]
    return {"fail_chance": round(float(clf.predict_proba(row)[0, 1]) * 100),
            "group": NAMES[int(km.predict(row)[0])]}
