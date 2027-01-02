import unittest
import pandas as pd
from predictive_analysis import train_binary

class PredictiveTests(unittest.TestCase):
    def test_fraud_holdout_and_scoring(self):
        df = pd.DataFrame({"amount": list(range(200)), "Class": [0]*180+[1]*20})
        result = train_binary(df, "Train a fraud classification model and evaluate ROC-AUC")
        self.assertNotIn("error", result)
        self.assertGreaterEqual(result["auc"], 0)
        self.assertLessEqual(result["auc"], 1)
        self.assertEqual(result["columns"], ["amount"])
        self.assertEqual(result["model"].predict_proba(pd.DataFrame({"amount":[12]})).shape, (1,2))
    def test_no_target(self):
        self.assertIn("error", train_binary(pd.DataFrame({"amount":[1,2]}), "predict fraud"))
    def test_descriptive_only(self):
        self.assertIsNone(train_binary(pd.DataFrame({"x":[1,2]}), "describe data"))

if __name__ == "__main__":
    unittest.main()
