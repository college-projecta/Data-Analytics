import pandas as pd
from vaccination_dashboard import dashboard

def test_state_dashboard():
    df = pd.DataFrame({"State":["Goa","Goa","Delhi"], "Date":["2021-01-01","2021-01-02","2021-01-02"], "First Dose":[10,20,30], "Second Dose":[2,4,5], "Male":[6,12,17], "Female":[4,8,18]})
    d = dashboard([("state.csv",df)])
    rows = {r["state"]:r for r in d["rows"]}
    assert rows["Goa"]["first"] == 20
    assert rows["Delhi"]["second"] == 5
    assert len(d["trend"]) == 3
    assert len(d["map"]) > 30

def test_unrelated_data():
    assert dashboard([("sales.csv",pd.DataFrame({"sales":[1,2]}))]) is None
