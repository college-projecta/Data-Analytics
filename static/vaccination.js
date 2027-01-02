function renderVaccinationDashboard(d, parent) {
 const el=(tag,txt)=>{const n=document.createElement(tag);if(txt!==undefined)n.textContent=txt;return n};
 const root=el('section');root.className='result-block';parent.prepend(root);
 root.append(el('h2','India vaccination dashboard'),el('p',d.note));
 const select=el('select');select.setAttribute('aria-label','Filter by state');
 select.append(new Option('All states',''));d.rows.forEach(r=>select.append(new Option(r.state,r.state)));root.append(select);
 const area=el('div');root.append(area);
 const fmt=n=>n==null?'N/A':Math.round(n).toLocaleString('en-IN');
 const ns='http://www.w3.org/2000/svg';
 const svg=(tag,attrs)=>{const n=document.createElementNS(ns,tag);Object.entries(attrs).forEach(([k,v])=>n.setAttribute(k,v));return n};
 const chart=(title,rows,fields)=>{
  const box=el('div');box.className='visual-card';box.append(el('h3',title));
  if(!rows.length||!fields.some(f=>d.fields.includes(f))){box.append(el('p','No matching data available.'));return box}
  const max=Math.max(1,...rows.flatMap(r=>fields.map(f=>r[f]||0)));
  rows.forEach(r=>{const line=el('div');line.style.margin='10px 0';line.append(el('strong',r.state));
   fields.filter(f=>d.fields.includes(f)).forEach((f,i)=>{const label=el('div',f+': '+fmt(r[f]));label.style.fontSize='12px';line.append(label);
    const track=el('div');track.style.cssText='height:12px;background:#303958;border-radius:6px;overflow:hidden';
    const bar=el('div');bar.style.cssText='height:100%;border-radius:6px;background:'+(i?'#e7b65c':'#8b7bff')+';width:'+Math.max(0,100*(r[f]||0)/max)+'%';track.append(bar);line.append(track);
   });box.append(line);
  });return box;
 };
 function draw(){
  area.replaceChildren();const state=select.value;const rows=d.rows.filter(r=>!state||r.state===state);
  const cards=el('div');cards.className='metric-grid';
  for(const f of d.fields){const vals=rows.map(r=>r[f]).filter(v=>v!=null);const c=el('div');c.className='metric-card';c.append(el('strong',vals.length?fmt(vals.reduce((a,b)=>a+b,0)):'N/A'),el('span',f));cards.append(c)}area.append(cards);
  area.append(chart('First dose vs second dose',rows,['first','second']),chart('Male vs female vaccination',rows,['male','female']));
  const rank=d.fields.includes('total')?'total':d.fields.includes('first')?'first':null;
  if(rank)area.append(chart('Top 10 states by '+rank,[...rows].filter(r=>r[rank]!=null).sort((a,b)=>b[rank]-a[rank]).slice(0,10),[rank]));
  const trend=el('div');trend.className='visual-card';trend.append(el('h3','Vaccination trend over time'));
  const field=d.fields.includes('total')?'total':d.fields.includes('first')?'first':null;
  const dates=new Map();if(field)for(const r of d.trend){if((!state||r.state===state)&&r[field]!=null)dates.set(r.date,(dates.get(r.date)||0)+r[field])}
  const pts=[...dates].sort((a,b)=>a[0].localeCompare(b[0]));
  if(pts.length>1){const max=Math.max(1,...pts.map(p=>p[1]));const s=svg('svg',{viewBox:'0 0 600 180',width:'100%',role:'img','aria-label':'Trend of '+field});
   s.append(svg('polyline',{points:pts.map((p,i)=>(20+i*560/(pts.length-1))+','+(155-130*p[1]/max)).join(' '),fill:'none',stroke:'#9c8bff','stroke-width':3}));
   trend.append(s,el('p',pts[0][0]+' to '+pts[pts.length-1][0]+' · '+field+' (sum of available state observations)'));
  }else trend.append(el('p','Insufficient dated observations.'));area.append(trend);
  const map=el('div');map.className='visual-card';map.append(el('h3','India · state vaccination map'));
  const s=svg('svg',{viewBox:'0 0 420 410',width:'100%',role:'img','aria-label':'Illustrative India state map'});
  const vals=new Map(rows.map(r=>[r.state.toLowerCase(),r[rank]]));const max=Math.max(1,...rows.map(r=>r[rank]||0));
  for(const g of d.map){let name=({'Orissa':'Odisha','Uttaranchal':'Uttarakhand'})[g.name]||g.name;const v=vals.get(name.toLowerCase());
   const p=svg('path',{d:g.d,fill:v==null?'#39415c':'hsl(250 75% '+(80-48*v/max)+'%)',stroke:'#11182e','stroke-width':0.7});
   const title=svg('title',{});title.textContent=name+': '+fmt(v);p.append(title);s.append(p);
  }map.append(s,el('p','Darker/lighter purple indicates value; grey = no matched data. Illustrative historical boundaries.'));area.append(map);
 }
 select.addEventListener('change',draw);draw();
}