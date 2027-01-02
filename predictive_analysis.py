"""Bounded binary classification for explicitly requested predictive analysis."""
import re
import numpy as np
import pandas as pd
from sklearn.model_selection import train_test_split
from sklearn.pipeline import make_pipeline
from sklearn.impute import SimpleImputer
from sklearn.preprocessing import StandardScaler
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score, average_precision_score, confusion_matrix, roc_curve, precision_score, recall_score, f1_score

def train_binary(df, question):
    q = (question or '').lower()
    fraud_target = any(re.sub(r'[\s-]+','_',str(c).lower().strip()) in {'is_fraud','fraud','fraudulent','isfraud'} and df[c].nunique(dropna=True)==2 for c in df.columns)
    normalized={str(c).strip().lower() for c in df.columns}
    fraud_target=fraud_target or ('class' in normalized and 'amount' in normalized and 'v1' in normalized)
    if not fraud_target and not re.search(r'fraud|classif|predict|roc.?auc|train.*model', q):
        return None
    aliases = {'class','target','label','is_fraud','fraud','fraudulent','isfraud','outcome'}
    candidates = [c for c in df.columns if re.sub(r'[\s-]+','_',str(c).lower().strip()) in aliases and df[c].nunique(dropna=True)==2]
    if len(candidates)!=1:
        return {'error':'Select a dataset with one identifiable binary target (e.g. Class or is_fraud). No model was trained.'}
    target=candidates[0]
    valid=df[target].notna()
    data=df.loc[valid]
    labels=data[target].astype(str)
    counts=labels.value_counts()
    if len(counts)!=2 or counts.min()<5:
        return {'error':'At least five examples of each class are needed for a stratified holdout.'}
    positive=next((v for v in counts.index if v.lower() in {'1','true','yes','fraud','fraudulent'}),counts.index[-1])
    y=(labels==positive).astype(int)
    cols=[c for c in data.select_dtypes(include='number').columns if c!=target and data[c].notna().any() and data[c].nunique()>1][:50]
    if not cols:
        return {'error':'No usable numeric predictors were found. No model was trained.'}
    X=data[cols].replace([np.inf,-np.inf],np.nan)
    # Limit compute while preserving both classes. Split before fitting preprocessing.
    Xtr,Xte,ytr,yte=train_test_split(X,y,test_size=.25,stratify=y,random_state=42)
    # Keep all minority examples when bounding training and evaluation cost.
    def bounded(x, labels, limit):
        if len(x)<=limit: return x,labels
        minority=labels[labels==1].index
        majority=labels[labels==0].index
        if len(minority)>=limit:
            return train_test_split(x,labels,train_size=limit,stratify=labels,random_state=42)[:2]
        keep=majority.to_series().sample(n=min(len(majority),limit-len(minority)),random_state=42).index
        idx=minority.append(keep)
        return x.loc[idx],labels.loc[idx]
    Xtr,ytr=bounded(Xtr,ytr,60000)
    Xte,yte=bounded(Xte,yte,30000)
    usable=[c for c in cols if Xtr[c].notna().any()]
    if not usable:
        return {'error':'No non-missing numeric predictors in the training split.'}
    model=make_pipeline(SimpleImputer(strategy='median'),StandardScaler(),LogisticRegression(class_weight='balanced',max_iter=300,random_state=42))
    model.fit(Xtr[usable],ytr)
    scores=model.predict_proba(Xte[usable])[:,1]
    pred=(scores>=.5).astype(int)
    tn,fp,fn,tp=confusion_matrix(yte,pred,labels=[0,1]).ravel()
    auc=float(roc_auc_score(yte,scores))
    ap=float(average_precision_score(yte,scores))
    fpr,tpr,_=roc_curve(yte,scores)
    indices=np.unique(np.linspace(0,len(fpr)-1,min(150,len(fpr))).astype(int))
    lines=[f'Binary classifier: logistic regression; target {target}; positive class {positive}.',
      f'Stratified holdout: {len(ytr):,} training and {len(yte):,} test rows; random seed 42. Bounded to 60,000 training and 30,000 test rows; all minority examples retained when possible. Test prevalence may differ from the source; ROC-AUC is less sensitive to this than precision.',
      'Class imbalance: balanced class weights fitted on training data only; median imputation and scaling fitted on training data only.',
      f'Held-out ROC-AUC: {auc:.4f}; average precision: {ap:.4f}.',
      f'At threshold 0.5: TN={tn}, FP={fp}, FN={fn}, TP={tp}.',
      f'Precision: {precision_score(yte,pred,zero_division=0):.4f}; recall: {recall_score(yte,pred,zero_division=0):.4f}; F1: {f1_score(yte,pred,zero_division=0):.4f}.',
      'Numeric predictors only. Random holdout may overestimate performance for time-dependent data; check leakage and validate on future data before use. Scores are not calibrated probabilities.']
    return {'roc':[[float(fpr[i]),float(tpr[i])] for i in indices], 'lines':lines,'auc':auc,'ap':ap,'target':str(target),'positive':str(positive),'columns':[str(c) for c in usable],
      'model':model,'features':usable}
