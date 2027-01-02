"""Domain-aware, read-only vaccination dashboard. No external API required."""
import json
from pathlib import Path
import pandas as pd

def norm(x):
    return ''.join(c for c in str(x).lower() if c.isalnum())

def state_name(x):
    s = str(x).strip()
    return {'orissa':'Odisha','uttaranchal':'Uttarakhand','nct of delhi':'Delhi','jammu & kashmir':'Jammu and Kashmir','andaman and nicobar islands':'Andaman and Nicobar','dadra and nagar haveli and daman and diu':'Dadra and Nagar Haveli and Daman and Diu'}.get(s.lower(),s)

def dashboard(datasets):
    frames = []
    for name, original in datasets:
        df = original.copy()
        df.columns = [norm(c) for c in df.columns]
        if df.columns.duplicated().any():
            continue
        def col(*names):
            return next((n for n in names if n in df.columns), None)
        state = col('state','statename','stateut','stateunionterritory')
        first = col('firstdose','doseone','totdose1','dose1','firstdoses')
        second = col('seconddose','dosetwo','totdose2','dose2','seconddoses')
        male, female = col('male','males'), col('female','females')
        total = col('totaldosesadministered','totalvaccinations','totaldoses','count')
        date = col('updatedon','date','vaccinationdate','datetime')
        if not state or not (first or second or male or female or total):
            continue
        out = pd.DataFrame({'state':df[state].map(state_name)})
        out = out[df[state].notna() & ~out.state.str.lower().isin(['india','total','nan',''])]
        for key, field in [('first',first),('second',second),('male',male),('female',female),('total',total)]:
            if field:
                out[key] = pd.to_numeric(df.loc[out.index,field].astype(str).str.replace(',','',regex=False),errors='coerce')
        if date:
            out['date'] = pd.to_datetime(df.loc[out.index,date],errors='coerce',dayfirst=True).dt.strftime('%Y-%m-%d')
        else:
            out['date'] = None
        frames.append(out)
    if not frames:
        return None
    data = pd.concat(frames,ignore_index=True)
    keys = ['first','second','male','female','total']
    keys = [k for k in keys if k in data]
    data = data.dropna(subset=['state'])
    # Prefer the latest dated observation for each state, not a sum of cumulative snapshots.
    data['_sort'] = data['date'].fillna('')
    data = data.sort_values('_sort',kind='stable')
    dated = data[data.date.notna()]
    trend = []
    if not dated.empty:
        daily = dated.groupby(['date','state'],as_index=False)[keys].last()
        for _, r in daily.iterrows():
            trend.append({k:(None if pd.isna(r[k]) else float(r[k])) for k in keys} | {'date':r['date'],'state':r['state']})
    latest = data.groupby('state',as_index=False)[keys].last()
    rows = []
    for _, r in latest.iterrows():
        rows.append({'state':r['state'],**{k:None if pd.isna(r[k]) else float(r[k]) for k in keys}})
    if not rows:
        return None
    geo = json.loads((Path(__file__).parent/'india_map.json').read_text())
    return {'rows':rows,'trend':trend,'fields':keys,'map':geo,
            'note':'Latest available value per state and measure; dated observations are not summed. Missing values are not zero. Map boundaries are illustrative and may reflect older administrative divisions.'}
