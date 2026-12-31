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

# Classification: will the score be below 50?
fail = (m.y < 50).astype(int)
clf = make_pipeline(StandardScaler(), LogisticRegression())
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
